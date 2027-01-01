import json
import subprocess

import pytest

from lrl.agents import ReplayRunner
from lrl.config import load_target
from lrl.orchestrator import Orchestrator
from lrl.util import glob_match, run_argv


def test_glob():
    assert glob_match("A/B/c.lean", "A/**") and glob_match("A/c.lean", "A/**")
    assert not glob_match("AB/c.lean", "A/**") and not glob_match("A/B/c.lean", "A/*")


def test_run_argv_refuses_strings(tmp_path):
    with pytest.raises(TypeError):
        run_argv("echo hi", tmp_path)
    assert run_argv(["echo", "`whoami`"], tmp_path).out.strip() == "`whoami`"   # no shell expansion


def test_checklist_overrides_pass(git_repo, tmp_path):
    fx = tmp_path / "fx"
    (fx / "critic").mkdir(parents=True)
    (fx / "critic" / "P1.txt").write_text(
        '<<<FILE review.json>>>\n{"verdict": "PASS", "checklist": {"mechanism_hidden": true, '
        '"naming_consistent": true, "documentary_deleted": false}, "reason": "x"}\n<<<END>>>')
    t = load_target(git_repo / "targets.toml")
    o = Orchestrator(t, tmp_path / "run", ReplayRunner(fx))
    rdir = tmp_path / "run" / "round1"
    for pid in ("P1", "P2"):
        (rdir / pid).mkdir(parents=True)
        (rdir / pid / "patch.diff").write_text("diff --git a/x b/x\n")
    o._critique(rdir, [{"id": "P1"}, {"id": "P2"}])
    r1 = json.loads((rdir / "P1" / "review.json").read_text())
    r2 = json.loads((rdir / "P2" / "review.json").read_text())
    assert r1["verdict"] == "VETO" and r1["forced"] and r2["verdict"] == "PASS"
    assert json.loads((rdir / "ranking.json").read_text()) == []     # only one PASS -> no pairs
    excl = subprocess.run(["git", "rev-parse", "--git-path", "info/exclude"], cwd=git_repo,
                          capture_output=True, text=True).stdout.strip()
    assert ".lrl/" in (git_repo / excl).read_text()


def test_ledger_events_match_schema(tmp_path):
    import re
    from pathlib import Path
    src = Path(__file__).parents[1] / "src" / "lrl"
    schema = json.loads((src / "schemas" / "ledger.schema.json").read_text())
    allowed = set(schema["properties"]["event"]["enum"])
    used = set()
    for f in src.glob("*.py"):
        used |= set(re.findall(r'\.append\(\s*"([a-z_]+)"', f.read_text()))
    assert used and used <= allowed, used - allowed
