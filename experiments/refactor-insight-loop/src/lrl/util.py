"""Small shared helpers. Every subprocess goes through `run_argv`: argv lists only, never a shell."""
from __future__ import annotations

import hashlib
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

ID_RE = re.compile(r"^[A-Za-z0-9-]{1,40}$")


@dataclass
class Proc:
    rc: int
    out: str
    secs: float


def run_argv(argv: list[str], cwd: Path, timeout: int = 7200, env: dict | None = None) -> Proc:
    """Run a command given as an argv list (no shell; agent-written text can never be interpreted)."""
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise TypeError("run_argv requires a list[str]")
    t = time.time()
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
        return Proc(p.returncode, (p.stdout or "") + (p.stderr or ""), time.time() - t)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        return Proc(124, out + f"\n[lrl] timeout after {timeout}s", time.time() - t)


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def glob_to_regex(pattern: str) -> re.Pattern:
    """gitignore-like glob: `**` spans directories, `*` stays within one path segment."""
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif c == "*":
            out += "[^/]*"
            i += 1
        elif c == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(c)
            i += 1
    return re.compile("^" + out + "$")


def glob_match(path: str, pattern: str) -> bool:
    return bool(glob_to_regex(pattern).match(path))


def module_of(path: Path, root: Path) -> str:
    rel = Path(path).resolve().relative_to(Path(root).resolve())
    return ".".join(rel.with_suffix("").parts)


def lean_files(root: Path, globs: list[str]) -> list[Path]:
    root = Path(root)
    out = []
    for p in sorted(root.rglob("*.lean")):
        rel = p.relative_to(root).as_posix()
        if rel.startswith(".lake/") or rel.startswith(".lrl/"):
            continue
        if any(glob_match(rel, g) for g in globs):
            out.append(p)
    return out
