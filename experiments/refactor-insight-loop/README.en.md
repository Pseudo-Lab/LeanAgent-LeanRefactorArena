# lean-refactor-loop

A multi-agent loop for **refactoring machine-checked Lean 4 / Mathlib proofs and extracting their essential ideas**, without letting any LLM grade its own work.

The loop does three things:

* **G1.** Makes the code shorter, more general and more idiomatic Mathlib, while keeping the frozen theorem unchanged.
* **G2.** Distils a human-readable `ESSENCE.md` in which every claim carries an epistemic badge:
  * `[L: decl]` Lean kernel
  * `[C: id]` oracle computation, mutation-tested
  * `[P]` hand proof
  * `[Lit: ref]` literature
  * `[Q]` open question
* **G3.** Feeds verified `[P]`/`[C]` insights back into a formalization round, turning them into `[L]`.

Correctness is decided only by deterministic tools: the Lean kernel, SHA-256 pinned challenge files, a static bypass scan, the `leanchecker` replay, and mutation-tested oracles. LLMs propose and criticise, but they never accept.

This is an implementation of the *Domain-Agnostic Architecture Specification v2.1*; see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

```
Layer 0  targets.toml          frozen contracts (sha256) · scope policies · oracle
Layer 1  deterministic core    Orchestrator · Static Analyzer · Gate v2 · Integrator v2 · Oracle+mutations
Layer 2  4 LLM roles           Theorist-Planner (RO) · Refactorer ×N (RW, worktrees)
                               Blind Critic (no tools; PASS/VETO + checklist + pairwise)
                               Distiller (RO) → Auditor (RO, cannot edit ESSENCE)
Layer 3  protocol              Phase 0 → Rounds 1..R → Phase 2 (≤2 cycles) → Phase 3 → Phase 4
```

## Install

```bash
pip install -e ".[dev]"          # Python ≥ 3.11; `pip install -e .` for runtime only
```

Requirements:
* **Lean**: `elan`/`lake` on `PATH`. The replay uses the `leanchecker` binary that ships with the toolchain.
* **Agents**: [Claude Code](https://docs.claude.com/en/docs/claude-code) (`claude -p`), with credentials configured.
* **Offline**: `--replay-fixtures` runs the whole pipeline from recorded agent outputs. This is useful for CI and for debugging the core.

## Quick start: the Abhyankar–Sathaye example

```bash
cd examples/abhyankar-sathaye
./setup.sh ~/as-project             # sparse-fetches openai/math @231fff3, pins Mathlib, builds
lrl check-config --config targets.toml --root ~/as-project
lrl gate         --config targets.toml --root ~/as-project      # baseline must be accept=true
lrl analyze      --config targets.toml --root ~/as-project --json static_map.json
lrl oracle       --config targets.toml --root ~/as-project      # 28 checks + 16 mutations
lrl run          --config targets.toml --root ~/as-project --run-dir ~/as-runs/1 --rounds 2 --phase3
```

A run writes the following to `--run-dir`:

```
baseline.json  static_map.json  oracle_results.json  ledger.jsonl
round1/{skeleton.md, proposals.jsonl, ranking.json, P01/{proposal.json, patch.diff, review.json, note.md, ...}}
distill1/cycle1/{ESSENCE.md, linkcheck.json, audit.md}  ESSENCE.md  audit.md  final_clean.json
```

Every merged proposal is a separate git commit, `[lrl rK] <id>: <intent>`, on the target repo. The ledger records each event: scope violations, vetoes, gate failures, merges, and gate calls per worktree.

## Using it on another proof

Write a `targets.toml` with the following sections. [`examples/abhyankar-sathaye/targets.toml`](examples/abhyankar-sathaye/targets.toml) is a complete, commented profile.

```toml
[project]
build_targets = ["MyLib"]
src_dirs      = ["MyLib/Topic"]

[[frozen_contracts]]               # one or more
challenge_file   = "Challenges/Main.lean"
challenge_sha256 = "…"             # `lrl hash Challenges/Main.lean`
theorem          = "MyLib.main_theorem"
solution_module  = "MyLib.Topic.Main"

[scope_policies]
editable = ["MyLib/Topic/**"]
downstream_compat = [ { glob = "MyLib/Users/**", rule = "type_ascription_only" } ]
                                   # rules: readonly | type_ascription_only | signature_preserving
[oracle]                           # optional; kind = "none" for purely abstract proofs
kind = "sympy"                     # sympy | scipy_mpmath | z3_smt | sage | python_bruteforce (label; same protocol)
script = "oracle/check.py"         # prints JSON lines {"id": "...", "pass": bool}
mutations = "oracle/mutations.toml"
```

Notes on the profile:
* The **oracle script** must re-type the mathematics independently; it must never import the Lean project.
* Every `[C: id]` badge in `ESSENCE.md` must refer to a check that at least one **mutation** makes fail. Otherwise the link check rejects it.

## Commands

| command | what it does |
|---|---|
| `lrl check-config` | validates the profile and checks the challenge hashes |
| `lrl hash FILE` | prints the sha256 of a file, for pinning challenges |
| `lrl gate` | Gate v2 on a directory: build, sorry check, contracts, axioms, bypass scan, `leanchecker` replay |
| `lrl analyze` | writes the `static_map.json` from the Lean static analyzer |
| `lrl oracle` | runs the oracle script and its mutation tests |
| `lrl integrate` | runs Integrator v2 on an existing round directory |
| `lrl run` | runs the full protocol |

## What is and isn't verified here

* **Unit tests** (`pytest`): cover config, scope policies (including the real `(K := ℂ)` downstream patch from case study #1), the bypass scan, the check-file generator, the integrator against a real git repo with a mocked gate, the agent tool scopes and the `claude` argv, the oracle and mutations, the link check, and the critic's forced VETO. Lean is not needed.
* **End-to-end** on real Lean (case study #1, [`docs/case-study-abhyankar-sathaye.md`](docs/case-study-abhyankar-sathaye.md)): the full protocol ran with `ReplayRunner`, which replays the recorded session-1 agent outputs. Everything else was live: Gate v2, `leanchecker`, the integrator commits, the oracle mutations, the link check and the clean rebuild.
* **The `ClaudeCodeRunner` path** builds the exact `claude -p` argv, and the tests check its tool allow and deny lists. It has not been exercised against a live model in this repository's CI.

## Security model

* **Process execution**: subprocesses take only an argv list (`run_argv` raises on strings), so no shell is ever involved.
* **Patch extraction**: the orchestrator extracts `patch.diff` from each worktree itself. It never trusts an agent's self-report.
* **Agent permissions**: enforced with `--allowedTools` / `--disallowedTools`.
  * Critic and ranker run with **no tools**, in an empty temp directory.
  * Planner, Distiller and Auditor are read-only.
  * The Refactorer can write only within `editable` and `downstream_compat` globs. It may call the gate wrapper at most `refactorer_gate_calls` times.
* **Protected files**: changes to challenge files, `lakefile*`, `lean-toolchain`, `lake-manifest.json` and `targets.toml` are rejected regardless of scope.
* **Bypass scan**: rejects `sorry`/`admit`, new `axiom`s, `native_decide`, `implemented_by`, `@[extern]`, `unsafe`, `debug.skipKernelTC` and any `set_option` outside an allowlist.
* **Frozen contracts**: re-checked from the root namespace, so a shadowing declaration cannot satisfy them.

## License

Apache-2.0. The example profile targets [openai/math](https://github.com/openai/math) (Apache-2.0), which is fetched at setup time and not vendored. See [`NOTICE`](NOTICE).
