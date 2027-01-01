# Architecture (spec v2.1 → implementation)

This document maps the *Lean Refactor & Insight Loop — Domain-Agnostic Architecture Specification v2.1* onto the code. Where the code deviates from or tightens the spec, this document says so.

## Design principles

1. **Zero self-grading.** Acceptance is decided only by:
   * `gate.run_gate`: Lean kernel, contracts, axioms, bypass scan, `leanchecker` replay;
   * `oracle.run_mutations`;
   * `linkcheck.check`.

   No LLM output is ever used as a pass signal. The Critic can only *remove* candidates (VETO) or *order* them.
2. **Core vs adapter.** `src/lrl` knows only Lean/Lake/git. Everything domain-specific lives in `targets.toml` plus the oracle script: paths, frozen theorems, oracle, budgets.
3. **Closed loop.** In Phase 3, `[P]`/`[C]` lines of `ESSENCE.md` become a `formalize` brief for an extra round.

## Layer 0 — `targets.toml` (`config.py`)

| key | meaning | enforced by |
|---|---|---|
| `[project] build_targets, src_dirs, permitted_axioms, paper` | what to build and measure | `gate`, `metrics`, `analyzer` |
| `[[frozen_contracts]] challenge_file, challenge_sha256, theorem, solution_module` | the statements that must not change | `config.check_contract_hashes`, `gate.make_check_file` |
| `[scope_policies] editable` | globs the Refactorer may change | `scope.check_patch`, Refactorer `Edit(glob)` tools |
| `[scope_policies] downstream_compat` | `{glob, rule}` with rule ∈ `readonly`, `type_ascription_only`, `signature_preserving` | `scope.check_patch` (+ `analyzer.signatures` for the last) |
| `[oracle] kind, script, mutations, mutation_required` | optional independent computation | `oracle.run_oracle` |
| `[gate] replay, allowed_set_options, extra_forbidden, timeout_secs` | Gate v2 knobs | `gate` |
| `[budget] rounds, proposals_per_round (≤6), refactorer_gate_calls (≤4), agent_timeout_secs, distill_audit_cycles (2)` | hard limits | orchestrator, gate wrapper |
| `[agents] runner, model, claude_bin` | which runner to use | `agents.make_runner` |

**Protected paths**, enforced regardless of the globs: every `challenge_file`, `lakefile.lean`/`lakefile.toml`, `lean-toolchain`, `lake-manifest.json` and `targets.toml`. A patch touching any of them is a scope violation.

## Layer 1 — deterministic core

| spec module | file | invariant as implemented |
|---|---|---|
| Orchestrator | `orchestrator.py`, `worktree.py`, `util.run_argv` | See the Orchestrator notes below. |
| Lean Static Analyzer | `analyzer.py` + `lean/StaticMap.lean.tmpl` | See the Static Analyzer notes below. |
| Gate v2 | `gate.py` | See the Gate v2 notes below. |
| Integrator v2 | `integrate.py` | See the Integrator v2 notes below. |
| Pluggable Oracle | `oracle/__init__.py` | See the Oracle notes below. |
| (new) Link checker | `linkcheck.py` | See the Link checker notes below. |

**Orchestrator**
* Everything is a Python call. There is no LLM orchestrator.
* All subprocesses go through argv lists; `run_argv` raises `TypeError` on a string.
* Each proposal gets its own `git worktree add --detach`, with `.lake/packages` symlinked and `.lake/build` copied.
* The orchestrator extracts `patch.diff` itself, with `git add -A && git diff --cached -M HEAD`.
* `.lrl/` and `.lake/` are added to `.git/info/exclude`.

**Static Analyzer**
* A generated Lean program imports the target modules and emits one `LRL_JSON` line per run. For each declaration it records:
  * module and kind;
  * reachability, by BFS over constants starting from **all** frozen theorems;
  * a hash of the type;
  * the instance classes in the signature;
  * unused binders.
* Python adds the import DAG, per-file metrics, duplicate proof bodies and `unreachable_in_src`.
* Missing roots are reported, never silently dropped.

**Gate v2.** The checks run in this order:
1. `lake build <targets>`, rejecting any `sorry` warning.
2. For each contract:
   * sha256 of the challenge file;
   * a root-namespace check file `.lrl/gate/Check{i}.lean`, which re-states the theorem from the challenge as `lrl_frozen_statement` and proves it with `exact <theorem>`. This defeats shadowing.
   * `#print axioms` ⊆ `permitted_axioms`.
3. A bypass scan over editable and downstream files. Comments and strings are stripped first. It rejects:
   * `sorry`, `admit` and `axiom`;
   * `native_decide`, `implemented_by`, `@[extern]`, `unsafe` and `debug.skipKernelTC`;
   * any `set_option` not on the allowlist.
4. A replay: `lake env leanchecker <src modules>`, optionally with `--fresh`.
5. Metrics.

The gate never touches git.

**Integrator v2**
* It refuses to run on a dirty tracked tree.
* Then, in order:
  1. a scope check on every candidate, and a drop of non-PASS candidates;
  2. an ordering: `generalize` first, then by Copeland score from the pairwise ranking, then by id;
  3. `git apply --3way --index`, then **Gate v2 on the main tree**, then `git commit` (checked);
  4. a ledger entry with the commit sha and the gate summary.
* On any failure it runs `git reset --hard` back to the pre-candidate HEAD and moves on.
* It never reads an agent's self-reported status.

**Oracle**
* The script is copied into a temp dir and run with `python -I`. It must print JSON lines `{"id", "pass", "detail"}`.
* Each mutation in `mutations.toml` (regex `pattern` → `replacement`, optional `expect_fail`) is applied to a copy. Each one is classified as `detected`, `NOT_DETECTED`, `crashed`, `not_applied` or `expected_checks_did_not_fail`.
* `ok` requires every mutation to be `detected`.
* `covered_checks` is the set of ids that some mutation flips.

**Link checker**
* `[L: decl]` must resolve, uniquely or by suffix, in `static_map.json`; the result records reachability.
* `[C: id]` must have passed and be mutation-covered.
* Counts are recorded for `[P]`, `[Lit]` and `[Q]`.
* The Auditor receives this report; it does not compute it.

## Layer 2 — LLM roles (`agents.py`, `prompts/*.md`, `schemas/*.json`)

| role | runner tools (`--allowedTools`) | sees | writes (whitelisted names only) |
|---|---|---|---|
| Theorist-Planner | `Read, Grep, Glob` (+ `Bash(<oracle cmd>)` if an oracle is configured) | sources, static-map digest, ledger, paper, oracle results, brief | `skeleton.md`, `proposals.jsonl` |
| Refactorer ×N | `Read, Grep, Glob`, `Edit/Write/MultiEdit(<editable and downstream globs>)`, `Bash(lake build:*)`, `Bash(lake env lean:*)`, `Bash(.lrl/bin/gate)` | its worktree and its one proposal | worktree edits; `note.md` |
| Blind Critic | **none**; runs in an empty temp dir | `patch.diff` + `skeleton.md`, inlined into the prompt | `review.json` |
| Ranker (Critic, pairwise mode) | **none** | two anonymised patches, in random order | `ranking.json` |
| Distiller | `Read, Grep, Glob` | final sources, skeleton, ledger, static map, oracle summary, paper | `ESSENCE.md` |
| Auditor | `Read, Grep, Glob` | `ESSENCE.md`, link-check report, sources | `audit.md` (ends with `VERDICT: CLEAN` or `VERDICT: DEFECTS`) |

`WebFetch`, `WebSearch`, `Task` and `NotebookEdit` are always on the deny list. Every role that is not granted `Bash`, write tools or read tools gets them on the deny list as well.

Outputs come back as `<<<FILE name>>> … <<<END>>>` blocks, and only whitelisted names per role are accepted. JSON outputs are validated against the schemas. For the Critic:
* an invalid `review.json`, or a checklist that contradicts PASS (`mechanism_hidden` or `documentary_deleted` true), is **forced to VETO**;
* the override is recorded (`"forced": true`).

The **gate budget** is enforced by `.lrl/bin/gate`, a wrapper in each worktree that counts calls and refuses after `refactorer_gate_calls`. The count is logged per candidate.

**Runners**
* `ClaudeCodeRunner` runs `claude -p <prompt> --output-format json --allowedTools … --disallowedTools … [--model …]` with a timeout.
* `ReplayRunner` reads recorded outputs from a fixtures directory; refactorer fixtures are `.diff` files applied with `git apply`. It is used for e2e tests and offline debugging.

## Layer 3 — protocol (`Orchestrator.run`)

```
Phase 0  hashes → baseline Gate v2 (must accept) → static_map.json → oracle_results.json (+mutations)
Round k  plan → implement (parallel worktrees, ≤ N) → critique (PASS/VETO + pairwise) → integrate → refresh map
         stop when 0 merges or k = rounds
Phase 2  distill → linkcheck → audit; on DEFECTS, redraw with audit + linkcheck as feedback (≤ 2 extra cycles)
Phase 3  (--phase3) [P]/[C] lines of ESSENCE → `formalize` brief → one more round → Phase 2 again
Phase 4  rm -rf .lake/build → Gate v2 with replay → final_clean.json
```

## Deviations from the spec text

* **Replay tool.** The spec names `lean4checker`. Upstream `lean4checker` tags stop at Lean v4.29; from v4.3x the toolchain ships `leanchecker`, and that is what is used. `replay = "none"` disables the replay, and is not recommended.
* **Pairwise ranking** is a separate, tool-less Critic invocation per PASS pair, so the absolute verdict and the relative ranking never share a context.
* **The Critic's isolation** is stronger than "can only read `patch.diff` and `skeleton.md`": it has no file tools at all, and both are inlined.
* **Signature preservation** for `signature_preserving` downstream files compares `type_hash` from the static analyzer, before and after.
* **The link checker** is an additional deterministic module. In the spec, the Auditor performs these checks itself.

## Corrections to spec §6 (case study #1)

The spec's summary of `as_findings.pdf` predates a literature check against OpenAI's own later work. The corrected status is as follows.

| # | spec §6 says | corrected status |
|---|---|---|
| 1 | Characteristic-free counterexample `[L]` | Unchanged `[L]`. The integral critical point (2,−1,0,1) gives non-coordinate + zero fibre ≅ 𝔸³ over any nontrivial commutative ring (as-lab). |
| 2 | Weighted homogeneity `[C][P]` | `[C]` confirmed. Oracle checks `I6` (Euler identity: F+1 is weighted-homogeneous of degree 5 for weights (5,1,−2,−3)) and `I10` (with deg λ = 5 the λ-Bézout identity is homogeneous of degree 10) are both mutation-covered. |
| 3 | Globally trivial bundle `[P][C]` | **Now `[L]`.** `FibreFamily.fibreEquiv`: K[h,u,v,w]/(F−c) ≅ K[X,Y,T] whenever `IsUnit (1+c)`, for any commutative ring K. **Credit:** over ℂ the relative form ℂ[h,u,v,w][(F+1)⁻¹] ≅ ℂ[t,t⁻¹][X,Y,T] is already proved in OpenAI's `CommutingDerivations/LocalizationEquivalence.lean`. Our contribution is only the extension to arbitrary K and to fibres over units. |
| 4 | Refutes the 4-dim Gutwirth–Kaliman analogue `[P][Lit]` | **Superseded; not a new result.** OpenAI's preprint "A stable coordinate that is not a coordinate in four variables" (2026-10-05) gives a polynomial in four variables whose **every** fibre is 𝔸³ and which is not a coordinate. That already refutes both the general-fibre (Kaliman-type) and the all-fibre statements in dimension 4. |

A history copy of the v1 role specification is in `docs/history/AGENTS_SPEC_v1.md`.
