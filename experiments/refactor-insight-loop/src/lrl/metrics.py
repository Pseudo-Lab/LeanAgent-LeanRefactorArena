"""Cheap static metrics (no Lean). Recursive, so relocating code is never counted as deleting it (L-2)."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

DECL = re.compile(r"^\s*(?:@\[[^\]]*\]\s*)?(?:private\s+|protected\s+|noncomputable\s+)*"
                  r"(theorem|lemma|def|abbrev|instance|structure|class)\b\s*([^\s:(\[{]*)", re.M)


def strip_comments(src: str) -> str:
    src = re.sub(r"/-.*?-/", "", src, flags=re.S)
    return re.sub(r"--[^\n]*", "", src)


def decl_blocks(code: str) -> list[tuple[str, str, str]]:
    ms = list(DECL.finditer(code))
    out = []
    for m, nxt in zip(ms, ms[1:] + [None], strict=True):
        out.append((m.group(1), m.group(2), code[m.start(): nxt.start() if nxt else len(code)]))
    return out


def file_metrics(p: Path) -> dict:
    raw = p.read_text()
    code = strip_comments(raw)
    lines = [ln for ln in code.splitlines() if ln.strip()]
    blocks = decl_blocks(code)
    return {
        "code_lines": len(lines),
        "theorems": sum(1 for k, _, _ in blocks if k in ("theorem", "lemma")),
        "defs": sum(1 for k, _, _ in blocks if k not in ("theorem", "lemma")),
        "longest_decl_lines": max((b.count("\n") for _, _, b in blocks), default=0),
        "simp_unbounded": len(re.findall(r"\bsimp(?!_)(?!\s+only)(?:\s*\[|\s*$|\s+at|\s*<;>)", code, re.M)),
        "ring": len(re.findall(r"\bring\b", code)),
        "linear_combination": len(re.findall(r"\blinear_combination\b", code)),
        "doc_comments": len(re.findall(r"/--", raw)),
    }


def collect(root: Path, src_dirs: list[str]) -> dict:
    root = Path(root)
    files = {}
    for d in src_dirs:
        for p in sorted((root / d).rglob("*.lean")):
            files[p.relative_to(root).as_posix()] = file_metrics(p)
    keys = ["code_lines", "theorems", "defs", "simp_unbounded", "ring", "linear_combination", "doc_comments"]
    total = {k: sum(f[k] for f in files.values()) for k in keys}
    total["longest_decl_lines"] = max((f["longest_decl_lines"] for f in files.values()), default=0)
    total["files"] = len(files)
    return {"total": total, "files": files}


def duplicate_proofs(root: Path, src_dirs: list[str], min_lines: int = 3) -> list[dict]:
    """Groups of declarations whose proof bodies are identical after whitespace/name normalization."""
    groups: dict[str, list[str]] = {}
    for d in src_dirs:
        for p in sorted((Path(root) / d).rglob("*.lean")):
            for _kind, name, block in decl_blocks(strip_comments(p.read_text())):
                if ":=" not in block:
                    continue
                body = block.split(":=", 1)[1]
                if body.count("\n") < min_lines:
                    continue
                norm = re.sub(r"\s+", " ", re.sub(r"\b[a-z]\w*'?\b", "_", body)).strip()
                groups.setdefault(hashlib.sha1(norm.encode()).hexdigest(), []).append(
                    f"{p.relative_to(root).as_posix()}:{name}")
    return [{"decls": v} for v in groups.values() if len(v) >= 2]
