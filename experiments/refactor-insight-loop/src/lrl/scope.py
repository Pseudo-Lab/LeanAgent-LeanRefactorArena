"""Deterministic scope policy check of a patch (`scope_policies` in targets.toml).

editable                         : any change allowed
downstream readonly              : no change allowed
downstream type_ascription_only  : each changed line must equal the old line plus inserted
                                   named arguments `(K := ℂ)` or type ascriptions `(e : T)` only
downstream signature_preserving  : statements (type hashes from the static map) of all existing
                                   declarations in the matching modules are unchanged
anything else, and protected files (challenges, lakefiles, toolchain, targets.toml): violation
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import Target
from .util import glob_match


@dataclass
class FileDiff:
    old: str | None
    new: str | None
    hunks: list[tuple[list[str], list[str]]] = field(default_factory=list)  # (removed, added) per hunk

    @property
    def path(self) -> str:
        return self.new or self.old or ""


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    rem: list[str] = []
    add: list[str] = []

    def flush():
        nonlocal rem, add
        if cur is not None and (rem or add):
            cur.hunks.append((rem, add))
        rem, add = [], []

    for line in text.splitlines():
        if line.startswith("diff --git "):
            flush()
            m = re.match(r"diff --git a/(\S+) b/(\S+)", line)
            cur = FileDiff(m.group(1) if m else None, m.group(2) if m else None)
            files.append(cur)
        elif line.startswith("--- "):
            if cur is not None:
                cur.old = None if line[4:].strip() == "/dev/null" else line[4:].strip().removeprefix("a/")
        elif line.startswith("+++ "):
            if cur is not None:
                cur.new = None if line[4:].strip() == "/dev/null" else line[4:].strip().removeprefix("b/")
        elif line.startswith("@@"):
            flush()
        elif line.startswith("-") and cur is not None:
            rem.append(line[1:])
        elif line.startswith("+") and cur is not None:
            add.append(line[1:])
        elif line.startswith(" ") or line == "":
            if rem or add:
                flush()
    flush()
    return files


NAMED_ARG_ANY = re.compile(r"\(\s*[A-Za-z_][\w'.]*\s*:=\s*[^()]*\)")
ASCRIPTION_ANY = re.compile(r"\(([^()]+?)\s:\s[^()]+\)")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def only_ascriptions_inserted(old: str, new: str, max_candidates: int = 10) -> bool:
    """`new` equals `old` after deleting some inserted named arguments `(K := ℂ)` and unwrapping some
    inserted type ascriptions `(e : T)` -> `e`. Alignment-free: tries subsets of candidate edits."""
    target = _norm(old)
    if _norm(new) == target:
        return True
    cands = [(m.start(), m.end(), "") for m in NAMED_ARG_ANY.finditer(new)]
    cands += [(m.start(), m.end(), m.group(1)) for m in ASCRIPTION_ANY.finditer(new)]
    cands = sorted(cands)[:max_candidates]
    for mask in range(1, 1 << len(cands)):
        chosen = [c for i, c in enumerate(cands) if mask >> i & 1]
        if any(x[1] > y[0] for x, y in zip(chosen, chosen[1:], strict=False)):      # overlapping edits
            continue
        s = new
        for st, en, rep in reversed(chosen):
            s = s[:st] + rep + s[en:]
        if _norm(s) == target:
            return True
    return False


def rule_for(target: Target, path: str) -> str:
    if path in target.protected_paths:
        return "protected"
    if any(glob_match(path, g) for g in target.editable):
        return "editable"
    for d in target.downstream:
        if glob_match(path, d.glob):
            return d.rule
    return "out_of_scope"


def check_patch(target: Target, patch: str, signature_check=None) -> dict:
    """Returns {"ok": bool, "violations": [...], "needs_signature_check": [paths]}.

    `signature_check(paths) -> list[str]` is called for files under `signature_preserving`;
    it must return the names of declarations whose statements changed.
    """
    violations, sig_paths = [], []
    for fd in parse_diff(patch):
        for path in {p for p in (fd.old, fd.new) if p}:
            rule = rule_for(target, path)
            if rule == "editable":
                continue
            if rule in ("protected", "out_of_scope", "readonly"):
                violations.append({"path": path, "rule": rule})
            elif rule == "type_ascription_only":
                if fd.old != fd.new:
                    violations.append({"path": path, "rule": rule, "why": "file added/removed/renamed"})
                    continue
                for rem, add in fd.hunks:
                    same_shape = len(rem) == len(add)
                    if not same_shape or not all(only_ascriptions_inserted(o, n)
                                                 for o, n in zip(rem, add, strict=True)):
                        violations.append({"path": path, "rule": rule, "why": "non-ascription change",
                                           "removed": rem[:3], "added": add[:3]})
                        break
            elif rule == "signature_preserving":
                sig_paths.append(path)
    if sig_paths:
        if signature_check is None:
            violations.append({"path": sig_paths, "rule": "signature_preserving", "why": "no signature checker"})
        else:
            changed = signature_check(sig_paths)
            if changed:
                violations.append({"path": sig_paths, "rule": "signature_preserving", "changed": changed[:20]})
    return {"ok": not violations, "violations": violations}
