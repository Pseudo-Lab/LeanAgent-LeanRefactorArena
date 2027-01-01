import json
import subprocess

import lrl.integrate as integ
from lrl.config import load_target
from lrl.ledger import Ledger


def make_patch(repo, path, content):
    p = repo / path
    old = p.read_text() if p.exists() else None
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    d = subprocess.run(["git", "diff", "--cached", "HEAD"], cwd=repo, capture_output=True, text=True).stdout
    subprocess.run(["git", "reset", "-q", "--hard", "HEAD"], cwd=repo, check=True)
    if old is None and p.exists():
        p.unlink()
    return d


def candidate(rdir, pid, patch, verdict="PASS", kind="restructure"):
    d = rdir / pid
    d.mkdir(parents=True)
    (d / "proposal.json").write_text(json.dumps({"id": pid, "kind": kind, "files": [], "intent": pid}))
    (d / "patch.diff").write_text(patch)
    (d / "review.json").write_text(json.dumps({"verdict": verdict, "checklist": {}}))


def test_copeland():
    s = integ.copeland(["a", "b", "c"], [{"a": "a", "b": "b", "winner": "a"},
                                         {"a": "a", "b": "c", "winner": "tie"},
                                         {"a": "b", "b": "c", "winner": "c"}])
    assert s == {"a": 1, "b": -2, "c": 1}


def test_integrate_round(git_repo, tmp_path_factory, monkeypatch):
    t = load_target(git_repo / "targets.toml")
    calls = []

    def fake_gate(target, root, replay=True, **kw):
        txt = (root / "Demo/Topic/Main.lean").read_text()
        calls.append(txt)
        return {"accept": "BROKEN" not in txt, "metrics": {"total": {"code_lines": txt.count("\n")}}, "checks": {}}

    monkeypatch.setattr(integ.gate, "run_gate", fake_gate)
    rdir = tmp_path_factory.mktemp("round1")
    candidate(rdir, "P-good", make_patch(git_repo, "Demo/Topic/Main.lean", "theorem a : True := trivial\n-- better\n"))
    candidate(rdir, "P-veto", make_patch(git_repo, "Demo/Topic/Other.lean", "x\n"), verdict="VETO")
    candidate(rdir, "P-scope", make_patch(git_repo, "Challenges/Main.lean", "changed\n"))
    candidate(rdir, "P-broken", make_patch(git_repo, "Demo/Topic/Main.lean", "BROKEN\n"))
    led = Ledger(tmp_path_factory.mktemp("led") / "ledger.jsonl")
    merged = integ.integrate_round(t, rdir, led, 1)
    assert merged == ["P-good"]
    log = subprocess.run(["git", "log", "--oneline"], cwd=git_repo, capture_output=True, text=True).stdout
    assert "[lrl r1] P-good" in log and log.count("\n") == 2
    ev = {(r["event"], r.get("id")): r for r in led.records()}
    assert ev[("drop", "P-veto")]["why"] == "veto"
    assert ev[("drop", "P-scope")]["why"] == "scope"
    assert ev[("integrate", "P-good")]["merged"] and ev[("integrate", "P-good")]["commit"]
    # P-broken conflicts with the merged P-good or fails the gate; either way it is not merged
    assert not ev[("integrate", "P-broken")]["merged"]
    assert subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=git_repo,
                          capture_output=True, text=True).stdout == ""


def test_refuses_dirty_tree(git_repo, tmp_path_factory):
    t = load_target(git_repo / "targets.toml")
    (git_repo / "Demo/Topic/Main.lean").write_text("dirty\n")
    try:
        integ.integrate_round(t, tmp_path_factory.mktemp("r"), Ledger(git_repo / "l.jsonl"), 1)
        raise AssertionError("should refuse")
    except integ.IntegrityError:
        pass


def test_commit_subject_is_short(git_repo, tmp_path_factory, monkeypatch):
    t = load_target(git_repo / "targets.toml")
    monkeypatch.setattr(integ.gate, "run_gate", lambda *a, **k: {"accept": True, "checks": {},
                                                                  "metrics": {"total": {"code_lines": 1}}})
    rdir = tmp_path_factory.mktemp("r")
    candidate(rdir, "P1", make_patch(git_repo, "Demo/Topic/Main.lean", "theorem a : True := trivial\n--x\n"))
    (rdir / "P1" / "proposal.json").write_text(json.dumps(
        {"id": "P1", "kind": "dedupe", "intent": "Merge the two lemmas. " + "Long rationale " * 30}))
    assert integ.integrate_round(t, rdir, Ledger(tmp_path_factory.mktemp("l") / "l.jsonl"), 2) == ["P1"]
    subj = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=git_repo, capture_output=True, text=True).stdout
    body = subprocess.run(["git", "log", "-1", "--format=%b"], cwd=git_repo, capture_output=True, text=True).stdout
    assert subj.strip() == "[lrl r2] P1 (dedupe): Merge the two lemmas." and "Long rationale" in body


def test_first_sentence():
    f = integ._first_sentence
    assert f("Quotient.lean: reimplement lift_pair. More.", 72) == "Quotient.lean: reimplement lift_pair."
    assert f("x " * 60, 20).endswith("…") and len(f("x " * 60, 20)) <= 21
