"""Pluggable Oracle sandbox + mutation testing.

An oracle is a standalone script (it must not import project code) that prints one JSON object
per check on stdout:  {"id": "I1", "pass": true, "detail": "..."}  and exits 0 iff all pass.
It runs with `python -I` in a fresh temporary directory.

Mutation testing: a TOML spec lists regex mutations of the script. A mutation is *detected* when
some check fails (the script still runs). Every check cited as `[C: id]` must be failed by at
least one detected mutation ("covered"), otherwise the check could be vacuous.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

from ..util import run_argv


def parse_lines(out: str) -> list[dict]:
    checks = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{") and '"id"' in line:
            try:
                d = json.loads(line)
                if "id" in d and "pass" in d:
                    checks.append(d)
            except json.JSONDecodeError:
                pass
    return checks


def run_script(script: Path, timeout: int = 1800, source: str | None = None) -> dict:
    with tempfile.TemporaryDirectory(prefix="lrl-oracle-") as td:
        dst = Path(td) / Path(script).name
        if source is None:
            shutil.copy(script, dst)
        else:
            dst.write_text(source)
        p = run_argv([sys.executable, "-I", str(dst)], Path(td), timeout=timeout)
    checks = parse_lines(p.out)
    return {"rc": p.rc, "secs": round(p.secs, 1), "checks": checks,
            "ok": p.rc == 0 and bool(checks) and all(c["pass"] for c in checks),
            "tail": p.out[-800:] if p.rc else ""}


def run_mutations(script: Path, spec: Path, timeout: int = 1800) -> dict:
    src = Path(script).read_text()
    muts = tomllib.loads(Path(spec).read_text()).get("mutation", [])
    results, covered = [], set()
    for i, m in enumerate(muts):
        new, n = re.subn(m["pattern"], m["replacement"], src, count=1, flags=re.M)
        r = {"index": i, "name": m.get("name", f"m{i}"), "applied": n == 1}
        if n != 1:
            r["status"] = "not_applied"
            results.append(r)
            continue
        out = run_script(script, timeout, source=new)
        failing = sorted(c["id"] for c in out["checks"] if not c["pass"])
        if not out["checks"]:
            r["status"] = "crashed"           # broke the script itself: not evidence of anything
        elif failing:
            r["status"] = "detected"
            covered |= set(failing)
        else:
            r["status"] = "NOT_DETECTED"
        exp = set(m.get("expect_fail", []))
        if exp and not exp <= set(failing):
            r["status"] = "expected_checks_did_not_fail"
        r["failing"] = failing
        results.append(r)
    ok = bool(results) and all(r["status"] == "detected" for r in results)
    return {"ok": ok, "mutations": results, "covered_checks": sorted(covered)}


def run_oracle(target, base_dir: Path | None = None) -> dict | None:
    """Run the oracle configured in targets.toml (paths relative to the config file)."""
    o = target.oracle
    if o.kind == "none":
        return None
    base = Path(base_dir or target.config_path.parent)
    res = run_script(base / o.script)
    res["kind"] = o.kind
    if o.mutations:
        res["mutation"] = run_mutations(base / o.script, base / o.mutations)
    all_ids = {c["id"] for c in res["checks"]}
    res["uncovered_checks"] = sorted(all_ids - set(res.get("mutation", {}).get("covered_checks", [])))
    res["accept"] = res["ok"] and (not o.mutation_required or res.get("mutation", {}).get("ok", False))
    return res
