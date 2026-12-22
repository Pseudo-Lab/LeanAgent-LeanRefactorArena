# Case study #1: OpenAI's Abhyankar–Sathaye counterexample

The target is `openai/math@231fff3`, `OAI/AlgebraicGeometry/AbhyankarSathaye`, built with Lean v4.34.1 and Mathlib `d13f23b7`. The profile is in `examples/abhyankar-sathaye/`.

## 1. End-to-end replay run of v2.1 (2026-12-22)

The command was:

```
lrl run --rounds 1 --phase3 --replay-fixtures examples/abhyankar-sathaye/replay
```

* **Agent outputs were replayed**: the session-1 recordings plus the hand-authored Phase-3 and distil/audit fixtures. Critic and ranker were defaulted.
* **Everything that decides was live**: Lean, Gate v2, `leanchecker`, git, the oracle, the mutations and the link check.
* **Hardware**: two CPU cores.
* **Wall time**: 10 min.

Artifacts are in [`case-study-run/`](case-study-run/), including `ledger.jsonl`, `final_clean.json`, `ESSENCE.md`, the link reports and `commits.txt`.

| step | result |
|---|---|
| Phase 0, baseline Gate v2 | accept. sha256, statement and axioms OK for the frozen contract; 0 bypass findings; `leanchecker` replay over 16 modules OK; 1083 code lines |
| Phase 0, oracle | 28/28 checks pass; 16/16 mutations detected; no uncovered check ids |
| Phase 0, static map | 479 declarations, 61 in `src_dirs` unreachable from the frozen theorem |
| Round 1 (5 proposals) | all 5 PASS the scope check and the critic. Integrated in the order generalize first, then by id; each was 3-way applied, gate+replay re-run on the main tree, and committed. 1083 → 989 lines (−94). |
| Phase 2, pass 1 | Cycle 1: the link checker rejected `[L: …fibreEquivDoesNotExist]` (`found=false`) and the audit said DEFECTS. Cycle 2: CLEAN. |
| Phase 3 | 2 `[P]/[C]` claims were promoted to a `formalize` brief. R2-P01 adds `FibreFamily.lean` (`fibreEquiv`) and passed scope and the gate; merged (+256 code lines). |
| Phase 2, pass 2 | CLEAN in one cycle. Badges: 3 `[L]` (`fibreEquiv` resolved; reported unreachable from the frozen theorem, as expected for a new result), 2 `[C]` mutation-covered, 1 `[Lit]`, 1 `[Q]` |
| Phase 4 | `rm -rf .lake/build`, clean build (58 s), gate, `leanchecker` (31 s): **accept** |

Unreachable declarations went 61 → 51 → 136. The v2.1 analyzer counts *everything* under `src_dirs`, including `Appendix/`. Relocating a file therefore does not make its declarations reachable, so the v1 figure "61 → 3" is not comparable. Round 2 adds the whole `FibreFamily` development, all of it unreachable from the frozen theorem.

The integrator wrote one commit per proposal. This fixes v1 defect D-9, where R1-P02's changes ended up inside another proposal's commit.

## 2. Session 1 (v1, manual orchestration)

* 2 rounds, 8/8 proposals merged.
* 1083 → 1012 lines under the v1 metric.
* The lessons L-1 to L-6 and the defects D-1 to D-9 are in [`history/AGENTS_SPEC_v1.md`](history/AGENTS_SPEC_v1.md). They are the reason for the deterministic modules in v2.1.

## 3. Mathematical findings, with corrected status

| claim | badge | notes |
|---|---|---|
| The integral critical point (2,−1,0,1) gives a counterexample over any nontrivial commutative ring | `[L]` | as-lab |
| F+1 is weighted-homogeneous of degree 5 for weights (5,1,−2,−3); the λ-Bézout identity is homogeneous of degree 10 | `[C: I6, I10]` | mutation-covered |
| K[h,u,v,w]/(F−c) ≅ K[X,Y,T] whenever 1+c is a unit, for any commutative ring K | `[L: fibreEquiv]` | Over ℂ, the relative form over {F ≠ −1} is already in OpenAI's `CommutingDerivations/LocalizationEquivalence.lean`. Only the extension to arbitrary K and to every unit fibre is new here. |
| "This refutes a 4-dimensional Kaliman-type statement" | withdrawn as a contribution | OpenAI's later preprint, *A stable coordinate that is not a coordinate in four variables* (2026-10-05), gives a non-coordinate in four variables with **all** fibres 𝔸³. That already refutes both the general-fibre and the all-fibre versions in dimension 4. |
