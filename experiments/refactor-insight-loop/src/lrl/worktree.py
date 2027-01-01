"""Isolated git worktrees for parallel Refactorers, sharing the prebuilt `.lake/packages`."""
from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

from .util import run_argv

EXCLUDES = [".lrl/", ".lake/"]


def ensure_excludes(root: Path):
    """Keep lrl's scratch space out of every diff (worktrees share .git/info/exclude)."""
    p = run_argv(["git", "rev-parse", "--git-common-dir"], root)
    excl = (root / p.out.strip() / "info" / "exclude") if not Path(p.out.strip()).is_absolute() \
        else Path(p.out.strip()) / "info" / "exclude"
    excl.parent.mkdir(parents=True, exist_ok=True)
    cur = excl.read_text() if excl.exists() else ""
    add = [e for e in EXCLUDES if e not in cur.split()]
    if add:
        excl.write_text(cur + ("" if cur.endswith("\n") or not cur else "\n") + "\n".join(add) + "\n")


def create(root: Path, path: Path, config_path: Path, gate_budget: int) -> Path:
    path = Path(path)
    if path.exists():
        remove(root, path)
    p = run_argv(["git", "worktree", "add", "-f", "--detach", str(path), "HEAD"], root)
    if p.rc != 0:
        raise RuntimeError(p.out)
    (path / ".lake").mkdir(exist_ok=True)
    pk = root / ".lake" / "packages"
    if pk.exists():
        os.symlink(pk.resolve(), path / ".lake" / "packages")
    if (root / ".lake" / "build").exists():
        shutil.copytree(root / ".lake" / "build", path / ".lake" / "build", symlinks=True)
    _write_gate_wrapper(path, config_path, gate_budget)
    return path


def _write_gate_wrapper(wt: Path, config_path: Path, budget: int):
    """`.lrl/bin/gate`: the Refactorer's only way to call the gate, at most `budget` times."""
    b = wt / ".lrl" / "bin"
    b.mkdir(parents=True, exist_ok=True)
    src_dir = Path(__file__).resolve().parent.parent
    script = f"""#!{sys.executable}
import json, sys
from pathlib import Path
sys.path.insert(0, {str(src_dir)!r})
from lrl.config import load_target
from lrl import gate
wt = Path(__file__).resolve().parents[2]
cnt = wt / ".lrl" / "gate_calls"
n = int(cnt.read_text()) if cnt.exists() else 0
if n >= {budget}:
    print(json.dumps({{"accept": False, "error": "gate budget exhausted ({budget} calls)"}}))
    sys.exit(2)
cnt.write_text(str(n + 1))
t = load_target(Path({str(Path(config_path).resolve())!r}), root=wt)
res = gate.run_gate(t, wt)
gate.dump(res, wt / ".lrl" / "gate_last.json")
print(json.dumps(gate.summary(res)))
sys.exit(0 if res["accept"] else 1)
"""
    f = b / "gate"
    f.write_text(script)
    f.chmod(f.stat().st_mode | stat.S_IEXEC)


def extract_patch(wt: Path) -> str:
    run_argv(["git", "add", "-A", "--", "."], wt)
    p = run_argv(["git", "diff", "--cached", "-M", "HEAD"], wt)
    return p.out if p.rc == 0 else ""


def gate_calls(wt: Path) -> int:
    f = Path(wt) / ".lrl" / "gate_calls"
    return int(f.read_text()) if f.exists() else 0


def remove(root: Path, path: Path):
    run_argv(["git", "worktree", "remove", "--force", str(path)], root)
    if Path(path).exists():
        shutil.rmtree(path, ignore_errors=True)
    run_argv(["git", "worktree", "prune"], root)
