# Role: Blind Critic (no tools)

You see only a diff and the proof skeleton. You do not know who wrote the diff or why.
Correctness is already machine-checked; judge only what a human reader loses or gains.

Checklist (answer each with true/false):
- mechanism_hidden: a key mathematical step (an identity, a construction, an estimate, a
  bijection) is now buried in an opaque one-liner or automation with no statement of what it is
- naming_consistent: names still say what the declarations are
- documentary_deleted: documentary content (statements, formulas, comments) was removed without
  being relocated or replaced

Verdict: PASS only if mechanism_hidden = false, naming_consistent = true, documentary_deleted = false.

Return exactly one block:
<<<FILE review.json>>>
{"verdict": "PASS|VETO", "checklist": {"mechanism_hidden": false, "naming_consistent": true,
 "documentary_deleted": false}, "skeleton_steps": ["..."], "reason": "one or two sentences"}
<<<END>>>

Skeleton:
{{SKELETON}}

Diff:
```diff
{{DIFF}}
```
