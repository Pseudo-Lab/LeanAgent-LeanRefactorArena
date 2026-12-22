"""Layer 0 — the Target Profile (`targets.toml`).

This is the only problem-specific input. The core never hard-codes paths, theorems or domains.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .util import sha256_file

DOWNSTREAM_RULES = {"readonly", "type_ascription_only", "signature_preserving"}
ORACLE_KINDS = {"none", "sympy", "scipy_mpmath", "z3_smt", "sage", "python_bruteforce"}
REPLAY_KINDS = {"leanchecker", "leanchecker-fresh", "none"}


class ConfigError(ValueError):
    pass


@dataclass
class Contract:
    challenge_file: str
    challenge_sha256: str
    theorem: str
    solution_module: str


@dataclass
class DownstreamRule:
    glob: str
    rule: str


@dataclass
class Oracle:
    kind: str = "none"
    script: str | None = None          # path (relative to targets.toml) of the oracle script
    mutations: str | None = None       # path of the mutation spec (TOML)
    mutation_required: bool = True


@dataclass
class GateOptions:
    replay: str = "leanchecker"
    # `set_option` names that are allowed in scanned files; everything else is flagged (T-1).
    allowed_set_options: list[str] = field(default_factory=lambda: [
        "maxHeartbeats", "maxRecDepth", "synthInstance.maxHeartbeats", "linter.*", "autoImplicit"])
    extra_forbidden: list[str] = field(default_factory=list)   # extra regexes
    timeout_secs: int = 7200


@dataclass
class Budget:
    rounds: int = 3
    proposals_per_round: int = 6
    refactorer_gate_calls: int = 4
    agent_timeout_secs: int = 3600
    distill_audit_cycles: int = 2


@dataclass
class Agents:
    runner: str = "claude-code"        # "claude-code" | "replay"
    model: str | None = None
    claude_bin: str = "claude"


@dataclass
class Target:
    root: Path
    config_path: Path
    build_targets: list[str]
    src_dirs: list[str]
    permitted_axioms: list[str]
    contracts: list[Contract]
    editable: list[str]
    downstream: list[DownstreamRule]
    oracle: Oracle
    gate: GateOptions
    budget: Budget
    agents: Agents
    paper: str | None = None

    @property
    def protected_paths(self) -> list[str]:
        """Files no patch may ever touch, whatever the globs say."""
        rel_cfg = self.config_path.resolve().relative_to(self.root.resolve()).as_posix() \
            if self.config_path.resolve().is_relative_to(self.root.resolve()) else None
        out = [c.challenge_file for c in self.contracts] + ["lakefile.lean", "lakefile.toml",
                                                          "lean-toolchain", "lake-manifest.json"]
        if rel_cfg:
            out.append(rel_cfg)
        return out

    def check_contract_hashes(self) -> list[str]:
        errs = []
        for c in self.contracts:
            p = self.root / c.challenge_file
            if not p.exists():
                errs.append(f"missing challenge file {c.challenge_file}")
            elif sha256_file(p) != c.challenge_sha256:
                errs.append(f"sha256 mismatch for {c.challenge_file}")
        return errs


def _req(d: dict, key: str, where: str):
    if key not in d:
        raise ConfigError(f"[{where}] missing required key '{key}'")
    return d[key]


def load_target(config_path: Path, root: Path | None = None) -> Target:
    config_path = Path(config_path).resolve()
    raw = tomllib.loads(config_path.read_text())
    proj = _req(raw, "project", "top")
    root = Path(root or proj.get("root") and (config_path.parent / proj["root"]) or config_path.parent).resolve()

    contracts = []
    for i, c in enumerate(raw.get("frozen_contracts", [])):
        where = f"frozen_contracts[{i}]"
        contracts.append(Contract(_req(c, "challenge_file", where), _req(c, "challenge_sha256", where),
                                  _req(c, "theorem", where), _req(c, "solution_module", where)))
    if not contracts:
        raise ConfigError("at least one [[frozen_contracts]] entry is required")

    sp = raw.get("scope_policies", {})
    editable = list(_req(sp, "editable", "scope_policies"))
    downstream = []
    for d in sp.get("downstream_compat", []):
        rule = _req(d, "rule", "downstream_compat")
        if rule not in DOWNSTREAM_RULES:
            raise ConfigError(f"unknown downstream rule '{rule}' (allowed: {sorted(DOWNSTREAM_RULES)})")
        downstream.append(DownstreamRule(_req(d, "glob", "downstream_compat"), rule))

    o = raw.get("oracle", {})
    oracle = Oracle(o.get("kind", "none"), o.get("script"), o.get("mutations"), o.get("mutation_required", True))
    if oracle.kind not in ORACLE_KINDS:
        raise ConfigError(f"unknown oracle kind '{oracle.kind}'")
    if oracle.kind != "none" and not oracle.script:
        raise ConfigError("oracle.script is required when oracle.kind != 'none'")
    if oracle.kind != "none" and oracle.mutation_required and not oracle.mutations:
        raise ConfigError("oracle.mutation_required = true needs oracle.mutations")

    g = raw.get("gate", {})
    gate = GateOptions(**{k: v for k, v in g.items() if k in GateOptions.__dataclass_fields__})
    if gate.replay not in REPLAY_KINDS:
        raise ConfigError(f"unknown gate.replay '{gate.replay}'")
    b = raw.get("budget", {})
    budget = Budget(**{k: v for k, v in b.items() if k in Budget.__dataclass_fields__})
    a = raw.get("agents", {})
    agents = Agents(**{k: v for k, v in a.items() if k in Agents.__dataclass_fields__})

    return Target(root=root, config_path=config_path,
                  build_targets=list(_req(proj, "build_targets", "project")),
                  src_dirs=list(_req(proj, "src_dirs", "project")),
                  permitted_axioms=list(proj.get("permitted_axioms", ["propext", "Quot.sound", "Classical.choice"])),
                  contracts=contracts, editable=editable, downstream=downstream, oracle=oracle,
                  gate=gate, budget=budget, agents=agents, paper=proj.get("paper"))
