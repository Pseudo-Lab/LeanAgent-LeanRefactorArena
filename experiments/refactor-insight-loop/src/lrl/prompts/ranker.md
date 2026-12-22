# Role: Pairwise Ranker (no tools)

Two diffs, A and B, both already passed the kernel and a blind checklist review. Which one makes
the proof easier for a specialist to understand and reuse (clearer mechanism, weaker hypotheses,
less incidental code)? Ties are allowed.

Return exactly one block:
<<<FILE ranking.json>>>
{"winner": "A|B|tie", "reason": "one sentence"}
<<<END>>>

Skeleton:
{{SKELETON}}

Diff A:
```diff
{{DIFF_A}}
```

Diff B:
```diff
{{DIFF_B}}
```
