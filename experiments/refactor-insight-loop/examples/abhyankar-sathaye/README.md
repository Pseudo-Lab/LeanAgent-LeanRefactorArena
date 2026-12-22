# Example: OpenAI's Abhyankar–Sathaye counterexample

The target is `OAI/AlgebraicGeometry/AbhyankarSathaye` from [openai/math](https://github.com/openai/math) (Apache-2.0), at commit `231fff3`, built with Lean v4.34.1 and Mathlib `d13f23b7`. The frozen theorem is

```lean
theorem OAI.AbhyankarSathaye.exists_noncoordinate_polynomial (n : ℕ) (hn : 4 ≤ n) :
    ∃ F : MvPolynomial (Fin n) ℂ,
      Nonempty ((MvPolynomial (Fin n) ℂ ⧸ Ideal.span {F}) ≃ₐ[ℂ] MvPolynomial (Fin (n - 1)) ℂ) ∧
      ¬ ∃ (equiv : MvPolynomial (Fin n) ℂ ≃ₐ[ℂ] MvPolynomial (Fin n) ℂ) (index : Fin n),
          equiv (MvPolynomial.X index) = F
```

It is pinned by the sha256 of `ComparatorChallenges/AbhyankarSathaye.lean`. `CommutingDerivations/**` imports this library, so it is `downstream_compat` with rule `type_ascription_only`: a refactor may only insert `(K := ℂ)`-style arguments there.

| file | purpose |
|---|---|
| `setup.sh` | Assembles the standalone Lake project: a sparse clone at the pinned commit, `lakefile.toml`, and the challenge files, then runs a hash check and the build. `SKIP_BUILD=1` assembles only. |
| `targets.toml` | The target profile. |
| `oracle/verify_fibres.py` | A SymPy oracle with 28 checks (identities I0–I10, fibre maps E1–E3, finite-field point counts E4). It re-types the polynomials and never imports Lean. |
| `oracle/mutations.toml` | 16 mutations. Each check id is flipped by at least one of them, and `lrl oracle` fails if any mutation goes undetected. |
| `replay/` | Recorded agent outputs for an offline end-to-end run. See below. |

## Live run (needs Claude Code)

```bash
./setup.sh ~/as-project
lrl run --config targets.toml --root ~/as-project --run-dir ~/as-runs/1 --rounds 2 --phase3
```

## Offline replay run (deterministic core only)

```bash
./setup.sh ~/as-project
lrl run --config targets.toml --root ~/as-project --run-dir ~/as-runs/replay \
        --rounds 1 --phase3 --replay-fixtures replay
```

`replay/` holds the following:

* **`planner/round1.txt`, `refactorer/R1-P0{1..5}.diff`**: the planner output and the five round-1 patches recorded in session 1. Session 1 was the first manual run of the loop.
* **`planner/round2.txt`, `refactorer/R2-P01.diff`**: a Phase-3 `formalize` proposal and its patch, which adds `FibreFamily.lean`. It turns the `[P]/[C]` claim "every fibre over a unit is K^[3]" into `[L: fibreEquiv]`. These are **hand-authored**, not model outputs.
* **`distiller/`, `auditor/`**: hand-authored drafts. Pass 1, cycle 1 contains a deliberately broken `[L]` link, so the link checker and the audit loop have something to reject.
* Critic and ranker outputs are not recorded. The `ReplayRunner` returns PASS and a tie for them.

In the replay, everything that *decides* is live:
* Gate v2 with the `leanchecker` replay;
* scope policies;
* the 3-way merges and commits;
* the static analyzer, the oracle and its mutations;
* the link checker;
* the clean rebuild.

See `docs/case-study-abhyankar-sathaye.md` for the recorded result.
