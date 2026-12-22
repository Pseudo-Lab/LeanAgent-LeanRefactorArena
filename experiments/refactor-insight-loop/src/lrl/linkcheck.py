"""Deterministic audit of epistemic badges in ESSENCE.md against the static map.

`[L: name]` must name an existing declaration (short names are resolved by suffix); reachability
is reported. `[C: id]` must name an oracle check that passed AND survived mutation testing.
"""
from __future__ import annotations

import re

BADGE = re.compile(r"\[(L|C|P|Lit|Q)(?::\s*([^\]]+))?\]")


def resolve(name: str, decls: dict[str, dict]) -> list[str]:
    name = name.strip().strip("`")
    if name in decls:
        return [name]
    return [n for n in decls if n.endswith("." + name)]


def check(essence: str, static_map: dict, oracle: dict | None = None, require_mutation: bool = True) -> dict:
    decls = {d["name"]: d for d in static_map.get("decls", [])}
    passed = {c["id"] for c in (oracle or {}).get("checks", []) if c.get("pass")}
    killed = set((oracle or {}).get("mutation", {}).get("covered_checks", []))
    report = {"L": [], "C": [], "counts": {}}
    for m in BADGE.finditer(essence):
        kind, arg = m.group(1), (m.group(2) or "").strip()
        report["counts"][kind] = report["counts"].get(kind, 0) + 1
        line = essence.count("\n", 0, m.start()) + 1
        if kind == "L":
            for name in [a for a in re.split(r"[,\s]+", arg) if a]:
                hits = resolve(name, decls)
                report["L"].append({"line": line, "name": name, "found": len(hits) == 1,
                                    "ambiguous": len(hits) > 1, "resolved": hits[:3],
                                    "reachable": bool(hits) and decls[hits[0]]["reachable"]})
        elif kind == "C":
            for cid in [a for a in re.split(r"[,\s]+", arg) if a]:
                report["C"].append({"line": line, "id": cid, "passed": cid in passed,
                                    "mutation_covered": cid in killed})
    report["ok"] = all(x["found"] for x in report["L"]) and all(
        x["passed"] and (x["mutation_covered"] or not require_mutation) for x in report["C"])
    return report
