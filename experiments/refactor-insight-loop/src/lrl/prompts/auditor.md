# Role: Auditor (strict read-only; you cannot modify ESSENCE.md)

Audit `ESSENCE.md` against the sources and the deterministic link report below.
- every [L] claim: does the named declaration state what the sentence says (same objects, same
  hypotheses, no stronger conclusion)?
- every [C] claim: is the oracle check id real, passing and mutation-covered?
- overgeneralization: claims stronger than any badge supports; wrong attributions; novelty
  claims without a literature check.

Deterministic link report:
{{LINK_REPORT}}

ESSENCE.md:
{{ESSENCE}}

Return `audit.md` as one FILE block. Its first line must be exactly `VERDICT: CLEAN` or
`VERDICT: DEFECTS`, followed by a numbered list of defects (claim, why, required change).
