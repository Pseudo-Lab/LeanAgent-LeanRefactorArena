"""Integrator v2 — the merge queue (release manager) for one round.

For each candidate patch: deterministic scope check -> drop VETOed -> order by pairwise rank ->
`git apply --3way --index` -> Gate v2 on the MAIN repo (never trusts self-reports) ->
`git commit` with check -> ledger. A failure at any step resets the main tree.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import gate, metrics
from .config import Target
from .ledger import Ledger
from .scope import check_patch
from .util import run_argv


class IntegrityError(RuntimeError):
    pass


def git(root: Path, *args: str, check: bool = True):
    p = run_argv(["git", *args], root, timeout=600)
    if check and p.rc != 0:
        raise IntegrityError(f"git {' '.join(args)} failed: {p.out[-500:]}")
    return p


def _first_sentence(text: str, limit: int) -> str:
    m = re.search(r"[.;](\s|$)", text)
    first = text[: m.start() + 1] if m else text
    if len(first) <= limit:
        return first
    cut = first[:limit].rsplit(" ", 1)[0]
    return cut + "…"


def copeland(ids: list[str], pairwise: list[dict]) -> dict[str, int]:
    """Copeland score from pairwise judgements {a, b, winner: a|b|"tie"}."""
    score = {i: 0 for i in ids}
    for j in pairwise:
        a, b, w = j.get("a"), j.get("b"), j.get("winner")
        if a not in score or b not in score or w == "tie":
            continue
        if w in (a, b):
            score[w] += 1
            score[b if w == a else a] -= 1
    return score


def load_candidates(round_dir: Path) -> list[dict]:
    out = []
    for d in sorted(p for p in round_dir.iterdir() if p.is_dir() and (p / "proposal.json").exists()):
        c = {"id": d.name, "dir": d, "proposal": json.loads((d / "proposal.json").read_text())}
        c["patch"] = (d / "patch.diff").read_text() if (d / "patch.diff").exists() else ""
        c["review"] = json.loads((d / "review.json").read_text()) if (d / "review.json").exists() \
            else {"verdict": "VETO", "reason": "no review"}
        out.append(c)
    return out


def integrate_round(target: Target, round_dir: Path, ledger: Ledger, rnd: int,
                    signature_check_for=None, replay: bool = True) -> list[str]:
    root = target.root
    if git(root, "status", "--porcelain", "--untracked-files=no").out.strip():
        raise IntegrityError("main tree has uncommitted tracked changes; refusing to integrate")
    cands = load_candidates(round_dir)
    ranking = json.loads((round_dir / "ranking.json").read_text()) if (round_dir / "ranking.json").exists() else []
    base_lines = metrics.collect(root, target.src_dirs)["total"]["code_lines"]

    eligible = []
    for c in cands:
        if not c["patch"].strip():
            ledger.append("drop", round=rnd, id=c["id"], why="empty patch")
            continue
        sig = signature_check_for(c["id"]) if signature_check_for else None
        sc = check_patch(target, c["patch"], sig)
        verdict = c["review"].get("verdict")
        rec = {"round": rnd, "id": c["id"], "kind": c["proposal"].get("kind"), "verdict": verdict,
               "checklist": c["review"].get("checklist"), "scope_ok": sc["ok"]}
        if not sc["ok"]:
            ledger.append("drop", **rec, why="scope", violations=sc["violations"])
            continue
        if verdict != "PASS":
            ledger.append("drop", **rec, why="veto", reason=c["review"].get("reason"))
            continue
        eligible.append(c)
        ledger.append("candidate", **rec)

    scores = copeland([c["id"] for c in eligible], ranking)
    eligible.sort(key=lambda c: (-scores[c["id"]], c["proposal"].get("kind") != "generalize", c["id"]))

    merged = []
    for c in eligible:
        patch = c["dir"] / "patch.diff"
        ap = run_argv(["git", "apply", "--3way", "--index", str(patch.resolve())], root, timeout=600)
        if ap.rc != 0:
            git(root, "reset", "-q", "--hard", "HEAD")
            ledger.append("integrate", round=rnd, id=c["id"], merged=False, why="conflict", log=ap.out[-400:])
            continue
        res = gate.run_gate(target, root, replay=replay)
        gate.dump(res, c["dir"] / "gate_integrated.json")
        if not res["accept"]:
            git(root, "reset", "-q", "--hard", "HEAD")
            ledger.append("integrate", round=rnd, id=c["id"], merged=False, why="post-merge gate",
                          gate=gate.summary(res))
            continue
        intent = " ".join(str(c["proposal"].get("intent", "")).split())
        subject = f"[lrl r{rnd}] {c['id']} ({c['proposal'].get('kind')}): " + _first_sentence(intent, 72)
        # check=True: the ledger never lies (D-9)
        git(root, "commit", "-q", "-m", subject, "-m", intent or "(no intent)")
        head = git(root, "rev-parse", "HEAD").out.strip()
        lines = res["metrics"]["total"]["code_lines"]
        ledger.append("integrate", round=rnd, id=c["id"], merged=True, commit=head,
                      copeland=scores[c["id"]], d_lines=lines - base_lines, code_lines=lines)
        base_lines = lines
        merged.append(c["id"])
    return merged
