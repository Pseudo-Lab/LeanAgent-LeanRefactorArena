"""Lean Static Analyzer (replaces the v1 LLM Cartographer).

Produces `static_map.json` deterministically:
  - import DAG (parsed from sources),
  - per declaration: kind, module, reachable-from-frozen-theorems (over ALL target modules,
    appendix included), statement hash, instance-class hypotheses, binders the proof never uses,
  - duplicated proof bodies and static metrics.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import metrics
from .config import Target
from .util import lean_files, module_of, run_argv

TMPL = Path(__file__).parent / "lean" / "StaticMap.lean.tmpl"


def import_dag(root: Path, files: list[Path]) -> dict[str, list[str]]:
    dag = {}
    for f in files:
        mods = []
        for line in f.read_text().splitlines():
            m = re.match(r"^\s*(?:public\s+)?import\s+(.+)$", line)
            if m:
                mods += m.group(1).split()
        dag[module_of(f, root)] = mods
    return dag


def analyze(target: Target, root: Path | None = None, include_downstream: bool = True) -> dict:
    root = Path(root or target.root)
    globs = [d.rstrip("/") + "/**" for d in target.src_dirs]
    if include_downstream:
        globs += [d.glob for d in target.downstream]
    files = lean_files(root, globs)
    mods = [module_of(f, root) for f in files]
    roots = [c.theorem for c in target.contracts]
    src = (TMPL.read_text()
           .replace("@IMPORTS@", "\n".join(f"import {m}" for m in mods))
           .replace("@ROOTS@", ", ".join(f"`{r}" for r in roots))
           .replace("@MODS_INSERT@", " |> ".join(f"(·.insert `{m})" for m in mods) or "id"))
    out = root / ".lrl" / "analyzer" / "StaticMap.lean"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(src)
    p = run_argv(["lake", "env", "lean", str(out.relative_to(root))], root, timeout=target.gate.timeout_secs)
    m = re.search(r"LRL_JSON (\{.*\})", p.out)
    if not m:
        return {"error": p.out[-3000:]}
    data = json.loads(m.group(1))
    data["decls"].sort(key=lambda d: d["name"])
    data["import_dag"] = import_dag(root, files)
    data["metrics"] = metrics.collect(root, target.src_dirs)
    data["duplicates"] = metrics.duplicate_proofs(root, target.src_dirs)
    src_mods = {module_of(f, root) for f in lean_files(root, [d.rstrip("/") + "/**" for d in target.src_dirs])}
    data["unreachable_in_src"] = [d["name"] for d in data["decls"]
                                  if d["module"] in src_mods and not d["reachable"]]
    return data


def signatures(static_map: dict, module_globs: list[str] | None = None) -> dict[str, str]:
    """name -> statement hash (for the `signature_preserving` downstream rule)."""
    return {d["name"]: d["type_hash"] for d in static_map.get("decls", [])}
