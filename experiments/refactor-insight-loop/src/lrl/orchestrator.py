"""Pure-Python orchestrator: the 5-phase closed loop of spec v2.1.

Phase 0  freeze & map      hashes, baseline gate, static map, oracle (+ mutation)
Round k  plan -> implement (parallel worktrees) -> blind critique + pairwise rank -> integrate
Phase 2  distill & audit   (auditor may not edit; up to `distill_audit_cycles` redraws)
Phase 3  insight-to-formalization (optional): [P]/[C] claims become `formalize` proposals
Phase 4  final clean verify  (fresh build + gate + replay)

No LLM decides anything here: budgets, scopes, verdict consistency, merge order and commits are code.
"""
from __future__ import annotations

import concurrent.futures as cf
import itertools
import json
import random
import re
import shutil
from pathlib import Path

from . import analyzer, gate, linkcheck, worktree
from . import oracle as oracle_mod
from .agents import tools_for
from .config import Target
from .integrate import integrate_round
from .ledger import Ledger
from .util import ID_RE

PKG = Path(__file__).parent
PROMPTS = PKG / "prompts"
SCHEMAS = PKG / "schemas"


def _prompt(role: str, **kw) -> str:
    text = (PROMPTS / "_common.md").read_text() + "\n" + (PROMPTS / f"{role}.md").read_text()
    for k, v in kw.items():
        text = text.replace("{{" + k + "}}", str(v))
    return text


def _validate(obj: dict, schema: str) -> list[str]:
    try:
        import jsonschema
    except ImportError:                                   # optional dependency
        return []
    v = jsonschema.Draft202012Validator(json.loads((SCHEMAS / schema).read_text()))
    return [e.message for e in v.iter_errors(obj)]


def digest(static_map: dict, limit: int = 60) -> str:
    decls = static_map.get("decls", [])
    unused = [f"{d['name']}: {d['unused_binders']}" for d in decls if d["unused_binders"]]
    classes = {}
    for d in decls:
        for c in d["instance_classes"]:
            classes[c] = classes.get(c, 0) + 1
    lines = [f"declarations: {len(decls)}; unreachable in src: {len(static_map.get('unreachable_in_src', []))}",
             "unreachable (sample): " + ", ".join(static_map.get("unreachable_in_src", [])[:limit]),
             "binders never used by the proof: " + "; ".join(unused[:limit]),
             "instance classes assumed (count): " + json.dumps(classes),
             "duplicated proof bodies: " + json.dumps(static_map.get("duplicates", [])[:20]),
             "metrics: " + json.dumps(static_map.get("metrics", {}).get("total", {}))]
    return "\n".join(lines)


class Orchestrator:
    def __init__(self, target: Target, run_dir: Path, runner, replay: bool = True, parallel: int = 3,
                 use_oracle: bool = True):
        self.t, self.run_dir, self.runner, self.replay, self.parallel = target, Path(run_dir), runner, replay, parallel
        self.use_oracle = use_oracle
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.ledger = Ledger(self.run_dir / "ledger.jsonl")
        self.static_map: dict = {}
        self.static_map_path = self.run_dir / "static_map.json"
        self.oracle: dict | None = None
        worktree.ensure_excludes(target.root)

    # ------------------------------------------------------------------ Phase 0
    def phase0(self) -> bool:
        self.ledger.append("phase", name="0-freeze-map")
        errs = self.t.check_contract_hashes()
        if errs:
            self.ledger.append("error", where="phase0", errors=errs)
            return False
        base = gate.run_gate(self.t, replay=self.replay)
        gate.dump(base, self.run_dir / "baseline.json")
        self.ledger.append("baseline", gate=gate.summary(base))
        if not base["accept"]:
            return False
        self.refresh_map("static_map.json")
        self.oracle = oracle_mod.run_oracle(self.t) if self.use_oracle else None
        if self.oracle is not None:
            (self.run_dir / "oracle_results.json").write_text(json.dumps(self.oracle, indent=1))
            self.ledger.append("oracle", accept=self.oracle["accept"], checks=len(self.oracle["checks"]),
                               uncovered=self.oracle["uncovered_checks"])
        return True

    def refresh_map(self, name: str):
        self.static_map = analyzer.analyze(self.t)
        self.static_map_path = self.run_dir / name
        self.static_map_path.write_text(json.dumps(self.static_map, indent=1))

    # ------------------------------------------------------------------ one round
    def round(self, k: int, brief: str = "Improve the code along domain-agnostic axes.") -> list[str]:
        self.ledger.append("phase", name=f"round-{k}", brief=brief[:500])
        rdir = self.run_dir / f"round{k}"
        rdir.mkdir(exist_ok=True)
        props = self._plan(k, rdir, brief)
        self.ledger.append("plan", round=k, proposals=[p["id"] for p in props])
        if not props:
            return []
        for p in props:
            (rdir / p["id"]).mkdir(exist_ok=True)
            (rdir / p["id"] / "proposal.json").write_text(json.dumps(p, indent=1, ensure_ascii=False))
        with cf.ThreadPoolExecutor(self.parallel) as ex:
            list(ex.map(lambda p: self._implement(k, rdir, p), props))
        self._critique(rdir, props)
        sig = self._signature_checker(rdir)
        merged = integrate_round(self.t, rdir, self.ledger, k, signature_check_for=sig, replay=self.replay)
        for p in props:
            worktree.remove(self.t.root, self.run_dir / "wt" / p["id"])
        if merged:
            self.refresh_map(f"static_map_after_round{k}.json")
        return merged

    def _plan(self, k: int, rdir: Path, brief: str) -> list[dict]:
        oracle_cmd = None
        if self.t.oracle.kind != "none":
            dst = self.t.root / ".lrl" / "oracle"
            dst.mkdir(parents=True, exist_ok=True)
            src = self.t.config_path.parent / self.t.oracle.script
            shutil.copy(src, dst / src.name)
            oracle_cmd = f"python3 -I .lrl/oracle/{src.name}"
        prompt = _prompt("planner", ORACLE_NOTE=f"You may run the oracle: `{oracle_cmd}`." if oracle_cmd else "",
                         STATIC_MAP=str(self.static_map_path), SRC_DIRS=self.t.src_dirs,
                         THEOREMS=[c.theorem for c in self.t.contracts], LEDGER=str(self.ledger.path),
                         PAPER=self.t.paper or "none", BRIEF=brief, DIGEST=digest(self.static_map),
                         N=self.t.budget.proposals_per_round, ROUND=k, EDITABLE=self.t.editable,
                         DOWNSTREAM=[(d.glob, d.rule) for d in self.t.downstream])
        res = self.runner.run("planner", f"round{k}", prompt, self.t.root, tools_for("planner", [], oracle_cmd))
        for name, body in res.files.items():
            (rdir / name).write_text(body)
        if "skeleton.md" in res.files:
            (self.run_dir / "skeleton.md").write_text(res.files["skeleton.md"])
        props, seen = [], set()
        for line in res.files.get("proposals.jsonl", "").splitlines():
            if not line.strip():
                continue
            try:
                p = json.loads(line)
            except json.JSONDecodeError:
                self.ledger.append("proposal_rejected", round=k, why="bad json", line=line[:200])
                continue
            errs = _validate(p, "proposal.schema.json")
            if errs or not ID_RE.match(str(p.get("id", ""))) or p["id"] in seen:
                self.ledger.append("proposal_rejected", round=k, id=str(p.get("id"))[:40], why=errs or "id")
                continue
            seen.add(p["id"])
            props.append(p)
            self.ledger.append("proposal", round=k, id=p["id"], kind=p["kind"], intent=p["intent"][:300])
        return props[: self.t.budget.proposals_per_round]

    def _implement(self, k: int, rdir: Path, p: dict):
        wt = worktree.create(self.t.root, self.run_dir / "wt" / p["id"], self.t.config_path,
                             self.t.budget.refactorer_gate_calls)
        globs = self.t.editable + [d.glob for d in self.t.downstream if d.rule != "readonly"]
        prompt = _prompt("refactorer", PROPOSAL=json.dumps(p, ensure_ascii=False), EDITABLE=self.t.editable,
                         DOWNSTREAM=[(d.glob, d.rule) for d in self.t.downstream],
                         GATE_BUDGET=self.t.budget.refactorer_gate_calls)
        res = self.runner.run("refactorer", p["id"], prompt, wt, tools_for("refactorer", globs))
        for name, body in res.files.items():
            (rdir / p["id"] / name).write_text(body)
        patch = worktree.extract_patch(wt)
        (rdir / p["id"] / "patch.diff").write_text(patch)
        self.ledger.append("refactor", round=k, id=p["id"], patch_bytes=len(patch),
                           gate_calls=worktree.gate_calls(wt), agent_rc=res.rc)

    def _critique(self, rdir: Path, props: list[dict]):
        skeleton = (self.run_dir / "skeleton.md").read_text() if (self.run_dir / "skeleton.md").exists() else ""
        passed = []
        for p in props:
            d = rdir / p["id"]
            diff = (d / "patch.diff").read_text()
            if not diff.strip():
                continue
            res = self.runner.run("critic", p["id"], _prompt("critic", SKELETON=skeleton, DIFF=diff[:60000]), None, [])
            try:
                review = json.loads(res.files.get("review.json", ""))
            except json.JSONDecodeError:
                review = {"verdict": "VETO", "checklist": {}, "reason": "unparseable review"}
            cl = review.get("checklist", {})
            # verdict must agree with the checklist (enforced here, not trusted)
            red = cl.get("mechanism_hidden", True) or not cl.get("naming_consistent", False) \
                or cl.get("documentary_deleted", True)
            if review.get("verdict") == "PASS" and red:
                review["verdict"], review["forced"] = "VETO", "checklist contradicts PASS"
            if _validate(review, "review.schema.json"):
                review["verdict"] = "VETO"
            (d / "review.json").write_text(json.dumps(review, indent=1, ensure_ascii=False))
            self.ledger.append("review", id=p["id"], verdict=review["verdict"], checklist=cl)
            if review["verdict"] == "PASS":
                passed.append(p["id"])
        rng = random.Random(len(passed))
        ranking = []
        for a, b in itertools.combinations(passed, 2):
            first, second = (a, b) if rng.random() < 0.5 else (b, a)     # counter position bias
            prompt = _prompt("ranker", SKELETON=skeleton, DIFF_A=(rdir / first / "patch.diff").read_text()[:30000],
                             DIFF_B=(rdir / second / "patch.diff").read_text()[:30000])
            res = self.runner.run("ranker", f"{first}__{second}", prompt, None, [])
            try:
                w = json.loads(res.files.get("ranking.json", "{}")).get("winner", "tie")
            except json.JSONDecodeError:
                w = "tie"
            ranking.append({"a": first, "b": second, "winner": {"A": first, "B": second}.get(w, "tie")})
        (rdir / "ranking.json").write_text(json.dumps(ranking, indent=1))

    def _signature_checker(self, rdir: Path):
        if not any(d.rule == "signature_preserving" for d in self.t.downstream):
            return None
        base = analyzer.signatures(self.static_map)

        def for_id(pid: str):
            def check(paths: list[str]) -> list[str]:
                wt = self.run_dir / "wt" / pid
                new = analyzer.signatures(analyzer.analyze(self.t, wt))
                mods = {p.removesuffix(".lean").replace("/", ".") for p in paths}
                return [n for n, h in base.items()
                        if any(d["module"] in mods for d in self.static_map["decls"] if d["name"] == n)
                        and new.get(n) != h]
            return check
        return for_id

    # ------------------------------------------------------------------ Phase 2
    def phase2(self) -> dict:
        self.ledger.append("phase", name="2-distill-audit")
        orc = self.oracle or {}
        oracle_summary = json.dumps({"checks": [(c["id"], c["pass"]) for c in orc.get("checks", [])],
                                     "mutation_covered": orc.get("mutation", {}).get("covered_checks", [])})
        feedback, report = "", {}
        self._distill_pass = getattr(self, "_distill_pass", 0) + 1
        for cycle in range(1, self.t.budget.distill_audit_cycles + 2):
            cdir = self.run_dir / f"distill{self._distill_pass}" / f"cycle{cycle}"
            cdir.mkdir(parents=True, exist_ok=True)
            res = self.runner.run("distiller", f"pass{self._distill_pass}-cycle{cycle}", _prompt(
                "distiller", SRC_DIRS=self.t.src_dirs, STATIC_MAP=str(self.static_map_path),
                PAPER=self.t.paper or "none", ORACLE_SUMMARY=oracle_summary, AUDIT_FEEDBACK=feedback),
                self.t.root, tools_for("distiller", []))
            essence = res.files.get("ESSENCE.md", "")
            (cdir / "ESSENCE.md").write_text(essence)
            report = linkcheck.check(essence, self.static_map, self.oracle,
                                     require_mutation=self.t.oracle.mutation_required)
            (cdir / "linkcheck.json").write_text(json.dumps(report, indent=1))
            ares = self.runner.run("auditor", f"pass{self._distill_pass}-cycle{cycle}", _prompt(
                "auditor", LINK_REPORT=json.dumps(report, indent=1), ESSENCE=essence), self.t.root,
                tools_for("auditor", []))
            audit = ares.files.get("audit.md", "VERDICT: DEFECTS\n1. auditor returned no audit.md")
            (cdir / "audit.md").write_text(audit)
            for name in ("ESSENCE.md", "linkcheck.json", "audit.md"):      # latest cycle at the top level
                shutil.copy(cdir / name, self.run_dir / name)
            clean = audit.strip().startswith("VERDICT: CLEAN") and report["ok"]
            self.ledger.append("audit", distill_pass=self._distill_pass, cycle=cycle, clean=clean, link_ok=report["ok"],
                               badges=report.get("counts"))
            if clean or cycle > self.t.budget.distill_audit_cycles:
                return {"clean": clean, "cycles": cycle}
            feedback = "Fix every defect in this audit and in the link report:\n" + audit
        return {"clean": False}

    # ------------------------------------------------------------------ Phase 3
    def phase3(self, k: int) -> list[str]:
        essence = (self.run_dir / "ESSENCE.md").read_text() if (self.run_dir / "ESSENCE.md").exists() else ""
        claims = [ln.strip() for ln in essence.splitlines() if re.search(r"\[(P|C:[^\]]*)\]", ln)]
        self.ledger.append("phase", name="3-insight-to-formalization", claims=len(claims))
        if not claims:
            return []
        brief = ("Insight-to-formalization round. Propose `formalize` proposals that turn these [P]/[C] "
                 "claims into Lean theorems (new declarations in editable paths; do not weaken existing "
                 "statements):\n- " + "\n- ".join(claims[:20]))
        return self.round(k, brief)

    # ------------------------------------------------------------------ Phase 4
    def phase4(self) -> dict:
        self.ledger.append("phase", name="4-final-clean")
        b = self.t.root / ".lake" / "build"
        if b.exists():
            shutil.rmtree(b)
        res = gate.run_gate(self.t, replay=True)
        gate.dump(res, self.run_dir / "final_clean.json")
        self.ledger.append("final", gate=gate.summary(res))
        return res

    # ------------------------------------------------------------------ all
    def run(self, rounds: int | None = None, phase3: bool = False, distill: bool = True) -> dict:
        if not self.phase0():
            return {"ok": False, "stage": "phase0"}
        merged_total, k = [], 0
        for k in range(1, (rounds or self.t.budget.rounds) + 1):
            merged = self.round(k)
            merged_total += merged
            if not merged:
                break
        audit = self.phase2() if distill else None
        if phase3 and distill:
            merged3 = self.phase3(k + 1)
            merged_total += merged3
            if merged3:                       # re-distill only if formalization changed the code
                audit = self.phase2()
        wt_dir = self.run_dir / "wt"
        if wt_dir.is_dir() and not any(wt_dir.iterdir()):
            wt_dir.rmdir()
        final = self.phase4()
        return {"ok": final["accept"], "merged": merged_total, "audit": audit}
