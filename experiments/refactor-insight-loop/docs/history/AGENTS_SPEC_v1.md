> **Historical document.** The v1 role specification from session 1 (7+1 agents, LLM orchestrator), kept for provenance.
> It is superseded by `docs/ARCHITECTURE.md` (v2.1). Its findings D-1..D-9 and lessons L-1..L-6 motivated the v2.1 changes.

# Lean Refactor & Insight Loop — Agent Architecture Specification

Version: session1 (2026-12-12/13). Document written 2026-12-20 for **independent verification**.
Repository: `as-lab/` (standalone Lake project). Lean `v4.34.1`, Mathlib `d13f23b7`.

How to read this document:
- **SPEC** is what the design prescribes: `loop/DESIGN.md`, `loop/prompts/*.md`, `loop/tools/*.py`, `loop/orchestrator.py`.
- **EXECUTED** is what actually happened in session1, with artifacts under `loop/runs/session1/`.
- Every factual claim has an ID `V#`. §10 lists how to check each one from the repository.
- Where SPEC and EXECUTED differ, §9 says so explicitly.

---

## 0. Purpose

Input: an AI-generated, kernel-checked Lean proof. The target here is OpenAI's `OAI/AlgebraicGeometry/AbhyankarSathaye`.

Goals:
- **(G1)** Improve it as Lean code (shorter, more general, more Mathlib-idiomatic) without changing what is proved.
- **(G2)** Extract a human-digestible account of its essential idea.
- **(G3)** Measure whether G1 and G2 conflict.

Design principle: **correctness is judged only by deterministic tools; generation and critique are done by different LLM agents; an agent never grades its own output.**

---

## 1. Global invariants

| ID | Invariant | Enforced by |
|---|---|---|
| INV-1 | The frozen theorem `OAI.AbhyankarSathaye.exists_noncoordinate_polynomial` keeps its exact statement (as in `ComparatorChallenges/AbhyankarSathaye.lean`). | Gate check (2) |
| INV-2 | Axioms used ⊆ {`propext`, `Quot.sound`, `Classical.choice`}. | Gate check (3) |
| INV-3 | No `sorry`. | Gate check (1). Also INV-2: `sorryAx` would appear as an axiom. |
| INV-4 | Library `OAI` builds, including `CommutingDerivations`, which imports the target. | Gate check (1), `build_targets = ["OAI"]` |
| INV-5 | Merged patches touch only paths under `OAI/AlgebraicGeometry/`. | Integrator `scope_ok` (deterministic) |
| INV-6 | Agents never edit `loop/targets.toml`, `loop/tools/**`, `ComparatorChallenges/**`, `Gate/**`, `lakefile*`, `lean-toolchain`. | Prompt only (`_common.md`). Mitigation: INV-5, plus the post-merge gate runs from the main repo's tools, not the worktree's. |
| INV-7 | Agent-written text never reaches a shell. | `integrate.py` uses argv lists; `orchestrator.py` filters proposal ids to `[A-Za-z0-9-]{1,40}`. Added mid-session (§9, D-6). |

---

## 2. Frozen contract — `loop/targets.toml`

```toml
challenge        = "ComparatorChallenges/AbhyankarSathaye.lean"   # statement with `sorry`
theorem          = "OAI.AbhyankarSathaye.exists_noncoordinate_polynomial"
solution_module  = "OAI.AlgebraicGeometry.AbhyankarSathaye.Counterexample"
module_prefix    = "OAI.AlgebraicGeometry.AbhyankarSathaye"
build_targets    = ["OAI"]
src_dir          = "OAI/AlgebraicGeometry/AbhyankarSathaye"
permitted_axioms = ["propext", "Quot.sound", "Classical.choice"]
```

The frozen statement mentions only Mathlib objects (`MvPolynomial`, `Ideal.span`, `≃ₐ`, `X`). A solution therefore cannot satisfy it by redefining project-level names.

---

## 3. Deterministic components (no LLM)

### 3.1 Gate — `loop/tools/gate.py`

Invocation: `python3 loop/tools/gate.py --root <dir> [--json OUT] [--skip-build]`. Exit code 0 iff `accept`.

| # | Check | Mechanism | Output fields |
|---|---|---|---|
| 1 | Build | `lake build OAI`. Fails if the exit code ≠ 0 or the log contains `declaration uses 'sorry'`. | `build_ok`, `sorry_free`, `build_errors`, `warnings`, `build_secs` |
| 2 | Statement | Generates `Gate/Check.lean`: imports the solution and copies the challenge file. It **removes `namespace`/`end`/`open` lines**, so the statement is elaborated at the root namespace and project names cannot shadow Mathlib names. It renames the theorem to `gate_frozen_statement` and proves it by `first \| exact T \| (apply T <;> assumption)`, where `T` is the fully qualified frozen theorem. | `statement_ok`, `statement_log` |
| 3 | Axioms | `#print axioms T` in the same file, parsed. Must be ⊆ `permitted_axioms`. | `axioms`, `axioms_ok` |
| 4 | Reach | Generates `Gate/Reach.lean` from `Reach.lean.tmpl`, a Lean metaprogram. It runs a BFS over `ConstantInfo.getUsedConstantsAsSet` from `T`. It lists every declaration from modules under `module_prefix`, skipping internal names, `congr_simp`, `eq_*` and `match_*`, that `T` does not reach. | `reach.own`, `reach.reachable`, `reach.unreachable[]` |
| 5 | Metrics | `metrics.py`: regex static counts over `src_dir`, **recursive** (`rglob`): code lines (non-blank, comments stripped), theorems, defs, `ring`, unbounded `simp`, `change`, docstrings, longest declaration. | `metrics.total`, `metrics.files` |

`accept = build_ok ∧ sorry_free ∧ statement_ok ∧ axioms_ok`. Checks 4 and 5 are informational only.

Known gaps (see also §8):
- Reach loads only the modules imported by `solution_module`, so `Appendix/` declarations never appear.
- No scan for kernel-bypassing options such as `set_option debug.skipKernelTC`. The source currently contains no `set_option` (V-17). A replay checker such as lean4checker or `leanprover/comparator` would close this.
- Metrics are heuristics.

### 3.2 Integrator — `loop/tools/integrate.py`

Invocation: `python3 loop/tools/integrate.py RUN_DIR ROUND`. It reads `RUN_DIR/roundK/<id>/{proposal.json, patch.diff, review.json}` and the worktrees `RUN_DIR/wt/<id>`.

For each proposal:

```
touched   = paths in patch.diff headers (+++ b/, --- a/)
scope_ok  = all touched paths start with "OAI/AlgebraicGeometry/"
d_lines   = code_lines(worktree src_dir) − code_lines(main src_dir)        # metrics.py, recursive
candidate = scope_ok ∧ ¬veto ∧ clarity ≥ 0 ∧ (d_lines < 0 ∨ clarity ≥ 1 ∨ kind = "generalize")
priority  = −0.05·d_lines + 2·clarity + 10·[kind = "generalize"]
```

Candidates are applied in descending priority:
1. `git apply --3way --index patch.diff`. On conflict: `git reset --hard`, log `conflict`, skip.
2. `gate.run(main repo)`. This is the main repo's gate, not the worktree's copy.
3. If accepted, `git commit` with the message as an argv list. Otherwise `git reset --hard` and log the failure.

Every decision is appended to `RUN_DIR/ledger.jsonl`.

Note: `ALLOWED_PREFIX` also admits `OAI/AlgebraicGeometry/CommutingDerivations/`. The rule that edits there are limited to `(K := ℂ)` ascriptions is **prompt-level only**. It was checked manually (V-12).

### 3.3 Worktree setup (orchestrator duty)

For each proposal id:
- `git worktree add --detach RUN_DIR/wt/<id> HEAD`
- `.lake/packages` symlinked to the main repo (shared prebuilt Mathlib, read-only by convention)
- `.lake/build` copied (warm incremental build)

The patch is produced as `git add -A OAI && git diff --cached -M HEAD -- OAI`, which captures renames and new files.

---

## 4. LLM roles

Common prefix for every role: `loop/prompts/_common.md`.

**"Tool scope"** is the `--allowedTools` string in `orchestrator.py`:
- `RO` = `Read,Grep,Glob,Bash(lake env lean:*),Bash(cat:*),Bash(ls:*)`
- `RW` = `RO + Edit,Write,Bash(python3 loop/tools/gate.py:*),Bash(lake build:*)`

The orchestrator is an untested draft. In session1 the roles ran as general-purpose sub-agents with **prompt-level** scope only (§9, D-1).

### A1 Cartographer
- **Purpose:** map of the formal proof.
- **Inputs:** `src_dir`, baseline gate JSON (`metrics`, `reach.unreachable`).
- **Output:** `RUN/map.md`:
  - (1) import DAG from the main file;
  - (2) per-file table `decl | kind | meaning | tag ∈ {CORE, IDENTITY, PLUMBING, PRESENTATION, DEAD} | used-by-main?`;
  - (3) hot spots: repeated proof shapes (≥3×), over-specialized hypotheses, hand-rolled lemmas that duplicate Mathlib, with evidence.
- **Write scope:** `map.md` only. **Tool scope:** RO.
- **Consumers:** A3.
- **Caveat:** in the map, `used-by-main?` must be overwritten by gate reach (lesson L-1).

### A2 Mathematician
- **Purpose:** human proof skeleton and generality audit.
- **Inputs:** `loop/context/paper.txt`, `src_dir`.
- **Output:** `RUN/skeleton.md`:
  - (1) 5–10 numbered steps at qualifying-exam level;
  - (2) Lean anchors `File.lean:decl` per step, flagging steps with none;
  - (3) essential vs incidental steps;
  - (4) Lean-only content;
  - (5) weakest hypotheses per step;
  - (6) paper–Lean discrepancies.
- **Write scope:** `skeleton.md` only. **Tool scope:** RO.
- **Consumers:** A3, A5, A6.

### A3 Planner
- **Purpose:** propose atomic refactors.
- **Inputs:** `map.md`, `skeleton.md`, the round's base gate JSON, `ledger.jsonl` (past outcomes; rejected ideas are not repeated without a new angle).
- **Output:** `RUN/roundK_proposals.jsonl`, at most N lines, schema §6.1, ranked by expected priority.
- **Rules:**
  - each proposal is atomic;
  - proposals should be file-disjoint where possible, because they run in parallel and merge sequentially;
  - preference order: generalization that exposes the idea > Mathlib replacement > deduplication > relocation of documentary code;
  - no pure golfing;
  - each proposal states an acceptance hypothesis.
- **Write scope:** the proposals file. **Tool scope:** RO.

### A4 Refactorer (one instance per proposal, run in parallel)
- **Purpose:** implement exactly one proposal.
- **Inputs:** one proposal and a private worktree.
- **Loop:** edit → `gate.py --root .` → fix. At most 4 gate calls; single-file `lake build <module>` is allowed between them.
- **Output:**
  - `RUN/roundK/<id>/result.json` (schema §6.2);
  - edits left uncommitted in the worktree.
- **Write scope:** `src_dir` inside its own worktree. CommutingDerivations edits are allowed only when the brief says so, and only as type ascriptions. **Tool scope:** RW.
- **Not trusted:** its `result.json` gate summary is self-reported. The Integrator re-gates in the main repo.

### A5 Reviewer (blind; one instance per patch)
- **Purpose:** a readability judgment independent of the author.
- **Inputs:** `patch.diff` and `skeleton.md` **only**. It must not open `result.json`, `proposal.json`, prototypes, the ledger, or worktrees.
- **Output:** `RUN/roundK/<id>/review.json`, schema §6.3, with this fixed rubric:
  - `clarity ∈ {−2..+2}`: does a reader who knows the skeleton find and understand the corresponding step better?
  - `idea_visibility`
  - `veto`: for golfed or opaque proofs, misleading names, generality that hides the idea, or documentary content deleted without relocation.
- **Write scope:** `review.json`. **Tool scope:** RO.

### A6 Distiller
- **Purpose:** the human-digestible proof.
- **Inputs:** final source, `skeleton.md`, ledger, paper.
- **Output:** `RUN/ESSENCE.md`:
  - (1) a one-paragraph idea without formulas;
  - (2) 4–6 load-bearing facts, each linked to refactored declarations;
  - (3) a plumbing ledger with line counts;
  - (4) open questions.
- Every claim is tagged `[Lean]`, `[sympy]`, `[종이]` (paper) or `[추측]` (conjecture); these tags were added by the session1 brief.
- **Write scope:** `ESSENCE.md`. **Tool scope:** RO.

### A7 Auditor
- **Purpose:** catch broken links and overclaims in A6's output.
- **Inputs:** `ESSENCE.md`, final gate JSON (reach), source.
- **Output:** `RUN/audit.md`:
  - checks that every link exists and is reachable, or is marked documentary;
  - checks that each claim's hypotheses match the linked Lean statement.
- **Write scope:** `audit.md`. In session1 it was also authorized to **fix `ESSENCE.md` in place** and append a "감사 결과" (audit results) section, and to compile temporary `Gate/Audit*.lean` files that it then deleted.

### O Orchestrator (the main session; also an LLM)
- **Duties:** environment and toolchain setup; worktree creation; patch extraction; scope check of diffs; running `integrate.py`; independent re-verification of agent math claims before they enter briefs (sympy); final clean rebuild; packaging.
- **Not allowed (by design):** writing proofs that bypass A4, or scoring patches (A5).
- **EXECUTED deviation:** O also wrote and fixed the deterministic tools mid-session (§9, D-6).

---

## 5. Protocol

```
Phase 0  freeze:      targets.toml; baseline gate → RUN/baseline.json (must accept)
Phase 1  understand:  A1 ∥ A2                       → map.md, skeleton.md
Round k  (k = 1..R_max):
         plan:        A3                             → roundK_proposals.jsonl
         execute:     A4 × N in parallel worktrees   → result.json, patch.diff (extracted by O)
         review:      A5 × N, blind                  → review.json
         integrate:   integrate.py                   → commits + ledger.jsonl
         stop if 0 merged or k = R_max (= 3)
Phase 2  distill:     A6 → ESSENCE.md ; A7 → audit.md (+ in-place fixes)
Phase 3  verify:      clean rebuild (remove .lake/build) + gate → RUN/final_clean.json
```

Budgets in SPEC: N ≤ 6 proposals per round, at most 4 gate calls per A4, R_max = 3. One reviewer per patch; a 2-reviewer majority is a TODO.

---

## 6. Schemas

### 6.1 Proposal (one JSON object per line)

```json
{"id": "R1-P03",
 "kind": "dead_code|generalize|mathlib_replace|restructure|rename|inline|extract_lemma",
 "files": ["…"], "intent": "…", "objective": "COMPACT|CLARITY|GENERALITY|UPSTREAM",
 "expected": {"code_lines": -20}, "risk": "low|med|high", "touches_statement_defs": false,
 "acceptance_hypothesis": "…", "cross_impact": "…"}
```

### 6.2 Refactorer result

```json
{"proposal_id": "…", "status": "accepted_by_gate|failed", "gate": {…}, "note": "≤5 lines"}
```

### 6.3 Review

```json
{"clarity": 1, "idea_visibility": "…", "veto": false, "reason": "…"}
```

### 6.4 Ledger

Two kinds of line:

```json
{"round": 1, "id": "R1-P02", "kind": "inline", "d_lines": -55, "clarity": 1, "veto": false,
 "scope_ok": true, "candidate": true, "priority": 4.75}
{"round": 1, "id": "R1-P02", "integrated": true, "code_lines": 1028, "dead_decls": 61}
```

---

## 7. Enforcement matrix (honest)

| Rule | Mechanism | Strength |
|---|---|---|
| Statement / axioms / sorry / build | Gate, re-run by the Integrator in the main repo after each merge | **hard** |
| Patch path scope (`OAI/AlgebraicGeometry/`) | Integrator `scope_ok` | **hard** |
| No edits to tools/contract | Prompt; worktree edits to tools are harmless because merges are path-scoped and the post-merge gate uses the main repo's tools | medium |
| CommutingDerivations: ascriptions only | Prompt + manual diff inspection | weak |
| Role tool scopes (read-only etc.) | `--allowedTools` in the orchestrator (untested); session1: prompt only | weak in session1 |
| Reviewer blindness | Prompt only; transcripts not archived | weak |
| Refactorer budget (≤ 4 gate calls) | Prompt; self-reported | weak |
| No shell injection | argv lists, id regex | hard (after D-6) |
| Commit actually happened before ledger says `integrated` | `check=True` on `git commit` | hard (after D-9); round 1 historical bug |

---

## 8. Threat model / known gaps

- **T-1 Kernel bypass.** Options such as `debug.skipKernelTC`, or `implemented_by` / `extern` tricks, are not scanned. Mitigation: replay with an independent checker. Current source: none present (V-17).
- **T-2 Statement drift via the challenge file.** The challenge file is protected only by convention. Verify it is identical to upstream `openai/math` (V-4).
- **T-3 Self-reported gate summaries in `result.json`.** They are ignored for decisions; the Integrator re-gates.
- **T-4 LLM judgment noise in `clarity`.** One reviewer, no calibration. Every review in session1 returned +1, so the clarity term did not discriminate between patches. In both rounds, acceptance in practice came from the gate, `d_lines` and `kind`, plus the veto option.
- **T-5 Reach blind spots.** Appendix modules are excluded, and constants used only by tactics but absent from proof terms do not count.
- **T-6 Shared `.lake/packages`.** Mathlib is mutable in principle. Its revision is pinned in `lake-manifest.json`; verify it.

---

## 9. As executed in session1

Code baseline: `60eb155` (upstream files). Loop scaffold: `ecee71d`. Final code: `f9ab200`. Session artifacts: `489861c`.

Outcomes. All 8 proposals were candidates and integrated with a passing post-merge gate. Each A4 reported passing on its first gate call (self-reported). All reviews were clarity +1 with no veto.

| Round | id | kind | Δ code lines | integrated |
|---|---|---|---|---|
| 1 | R1-P01 | dead_code (relocate to `Appendix/`) | −11 | ✓ |
| 1 | R1-P02 | inline (`linear_combination`) | −55 | ✓ (committed inside `3f0d69f`, D-9) |
| 1 | R1-P03 | generalize (slice 1) | +1 | ✓ |
| 1 | R1-P04 | mathlib_replace (`liftₐ`) | −24 | ✓ |
| 1 | R1-P05 | mathlib_replace (`Fin.castLE`) | −5 | ✓ |
| 2 | R2-P01 | generalize (slice 2, headline over any nontrivial `CommRing`) | +18 | ✓ |
| 2 | R2-P02 | restructure (clarity fixes from R1 reviews) | +6 | ✓ |
| 2 | R2-P03 | mathlib_replace (`derivation_ext`) | −1 | ✓ |

Totals: code lines 1083 → 1012 (Σ = −71); unreachable declarations 61 → 3.

Deviations from SPEC:

- **D-1** Roles ran as general-purpose sub-agents with full tool access; scope was enforced by prompt only. `orchestrator.py` (`claude -p`) was **not executed**.
- **D-2** Mathlib cache download was blocked, so Mathlib was built from source (~35 min, 2 cores).
- **D-3** Phase 1 ran with a hand-traced reach, because the Mathlib build was still running. The deterministic reach later contradicted A1 on `F_not_coordinate` (lesson L-1).
- **D-4** Additional tool use beyond the role scopes:
  - A2 used Python exact arithmetic.
  - The R2 Planner compiled scratch files and **wrote prototype patches** (`round2_P02_prototype.diff`, which despite its name is for R2-P01, and `round2_P03_prototype.diff`). A4s were told they could start from them; A5s were told not to open them.
  - A6 and A7 used sympy; A7 compiled temporary `Gate/Audit*.lean`.
- **D-5** The Integrator was not run for round 1 until O had written it; round 1 used the same rule via the same script.
- **D-6** Tool fixes during the session:
  - `metrics.py` was made recursive, because relocation had looked like deletion (−264 vs real −11).
  - The Reach filter skips auto-generated declarations.
  - The gate builds all of `OAI`.
  - Shell-injection fix: commit `1662b0b` has a mangled message, because backticks in proposal text were executed by the shell before the fix in `8997f9d`.
- **D-7** O independently re-verified agent math claims before using them: sympy for the integer critical point and for the weighted homogeneity. O also ran the final clean rebuild.
- **D-8** Before writing `ESSENCE.md`, A6 was told that the integer critical point and the K-generic headline had been verified.

- **D-9 Commit attribution bug (historical).** Before `8997f9d`, `integrate.py` ran `git commit` through a shell and did
  not check its exit status.
  - R1-P02's commit did not happen, but the ledger recorded `"integrated": true` (its post-merge gate did pass).
  - Its staged changes were then committed together with R1-P04 in `3f0d69f`.
  - Correctness is unaffected: the gate ran with R1-P02 applied (`round1/R1-P02/gate_integrated.json`) and again after every
    later merge. Per-commit attribution in round 1 is wrong for that one pair.
  - The current `integrate.py` uses `subprocess.run([...], check=True)`.

Lessons:
- **L-1** Hand traces disagree with deterministic reach, so reach wins.
- **L-2** Relocation must not count as deletion.
- **L-3** Agent text must never reach a shell.
- **L-4** G1 and G2 conflict in practice. R1-P02 hid the compatibility identity behind a certificate; the blind reviewer flagged it and R2-P02 restored it.
- **L-5** The Distiller over-generalized 7 claims, and the Auditor corrected all 7.
- **L-6** The Planner prototyping blurs its role.

---

## 10. Verification checklist (for an independent agent)

Run from `as-lab/` with `export PATH=$HOME/.elan/bin:$PATH`, after `lake build OAI` (or `lake exe cache get` if the network allows).

| ID | Claim | How to verify | Expected |
|---|---|---|---|
| V-1 | Final code passes the gate | `python3 loop/tools/gate.py --root .` | `"accept": true`, axioms ⊆ permitted |
| V-2 | Gate's statement check is at root namespace | Inspect generated `Gate/Check.lean` | No `namespace`/`open` lines; `theorem gate_frozen_statement … := by first \| exact OAI.AbhyankarSathaye.exists_noncoordinate_polynomial \| …` |
| V-3 | The gate is not vacuous | Insert `sorry` into any lemma on the main path, or change the challenge statement in a scratch copy; rerun | `accept: false` |
| V-4 | Challenge file is unchanged from upstream | `git diff 60eb155 HEAD -- ComparatorChallenges/` | empty |
| V-5 | Only expected paths changed | `git diff --name-only 60eb155 f9ab200` | Lean code changes only under `OAI/AlgebraicGeometry/`; the rest is `loop/`, `Gate/`, `.gitignore`, and `lake-manifest.json` (first committed after the baseline; created by `lake update`) |
| V-6 | Loop commits and attribution | `git log --oneline 60eb155..f9ab200` and `git show --stat <c>` | 7 `[loop rN]` commits. R1-P02's changes (LiftingIdentities, Plane, Reconstruction) are **inside `3f0d69f`**, which is labelled R1-P04 (see D-9). `1662b0b` (R1-P05) has a mangled message |
| V-7 | Ledger is consistent with metrics | Sum `d_lines` of candidate entries; compare with `baseline.json` / `final_clean.json` | −71 = 1012 − 1083 |
| V-8 | Each merged patch is in scope | For each `loop/runs/session1/round*/*/patch.diff`, list `+++ b/` paths | all start with `OAI/AlgebraicGeometry/` |
| V-9 | Reviews exist and match the ledger | Compare `review.json` with ledger entries | clarity 1, veto false ×8 |
| V-10 | Post-merge gate per patch | `round*/*/gate_integrated.json` | `accept: true` ×8 |
| V-11 | Generic headline theorem exists with the stated type and axioms | `lake env lean notes/verify/NoteCheck.lean` | matches `notes/verify/lean_check_output.txt` |
| V-12 | CommutingDerivations changes are ascriptions only | `git diff 60eb155 HEAD -- OAI/AlgebraicGeometry/CommutingDerivations` | exactly two lines gain `(K := ℂ)` |
| V-13 | Dead declarations 61 → 3 | `reach.unreachable` in `baseline.json` / `final_clean.json` | 61 / 3 (`R`, `map_Alpha`, `map_Beta`) |
| V-14 | Relocation, not deletion (R1-P01) | `git show 9e42607 --stat` | renames into `Appendix/`; small net deletion |
| V-15 | Prompts match §4 | `cat loop/prompts/*.md` | as quoted |
| V-16 | Integrator rule matches §3.2 | Read `loop/tools/integrate.py` lines with `ok =` / `prio =` | as quoted |
| V-17 | No kernel-bypass constructs | `grep -rn "set_option\|skipKernelTC\|native_decide\|implemented_by\|extern" OAI/AlgebraicGeometry/AbhyankarSathaye` | no matches |
| V-18 | Mathlib pin | `python3 -c "import json;print([p['rev'] for p in json.load(open('lake-manifest.json'))['packages'] if p['name']=='mathlib'])"` | `d13f23b7…` |

## 11. Post-session addition (2026-12-20, outside the loop)

`OAI/AlgebraicGeometry/AbhyankarSathaye/FibreFamily.lean` (357 lines) formalizes Theorem 4.1 of `as_findings.pdf`:
`fibreEquiv : IsUnit (1 + c) → (K[h,u,v,w] ⧸ (F - C c)) ≃ₐ[K] K[X,Y,T]`.
- **Who wrote it:** the orchestrator, directly. No Planner, Refactorer or Reviewer agents were involved, so none of the
  §4 role guarantees apply to this file.
- **What was checked:**
  - It passes the same gate: frozen statement unchanged, axioms ⊆ permitted, `lake build OAI` including
    CommutingDerivations. This was confirmed both incrementally (`loop/runs/session1/fibre_gate.json`) and on a clean
    rebuild (`fibre_gate_clean.json`).
  - It contains no `set_option`, `sorry`, `axiom` or kernel-bypass constructs.
- **Existing files:** it adds declarations only; no existing file was modified.

| ID | Claim | How to verify | Expected |
|---|---|---|---|
| V-19 | Fibre theorem holds as stated, with standard axioms | `lake env lean` on `notes/verify/FibreCheck.lean` | matches `fibre_check_output.txt`; three `depends on axioms: [propext, Classical.choice, Quot.sound]` lines |
| V-20 | No existing Lean file changed by the addition | `git diff f9ab200 HEAD --stat -- OAI` | only `FibreFamily.lean` added |

Out of scope for this document: the mathematical claims of `notes/as_findings.pdf`. They have their own verification procedure in its Appendix A.
