from pathlib import Path

from lrl.config import load_target
from lrl.scope import check_patch, only_ascriptions_inserted, parse_diff

FIX = Path(__file__).parent / "fixtures"


def diff(path, old, new):
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n"
            f"-{old}\n+{new}\n")


def test_real_commuting_derivations_ascriptions_pass():
    assert only_ascriptions_inserted("theorem t : extendedF (by decide : 4 ≤ 4) = F := by",
                                     "theorem t : extendedF (K := ℂ) (by decide : 4 ≤ 4) = F := by")
    files = parse_diff((FIX / "commuting_ascriptions.diff").read_text())
    assert len(files) == 2 and all(len(f.hunks) == 1 for f in files)
    for f in files:
        for rem, add in f.hunks:
            assert all(only_ascriptions_inserted(o, n) for o, n in zip(rem, add, strict=True))


def test_type_change_is_not_an_ascription():
    assert not only_ascriptions_inserted("theorem t (n : ℕ) : P n", "theorem t (n : ℤ) : P n")
    assert not only_ascriptions_inserted("lemma a := foo", "lemma a := bar")
    assert only_ascriptions_inserted("exact h x", "exact h (x : ℝ)")


def test_policies(target_dir):
    t = load_target(target_dir / "targets.toml")
    assert check_patch(t, diff("Demo/Topic/A.lean", "a", "b"))["ok"]
    assert check_patch(t, diff("Demo/Down/B.lean", "f x", "f (K := ℂ) x"))["ok"]
    assert not check_patch(t, diff("Demo/Down/B.lean", "f x", "g x"))["ok"]
    assert not check_patch(t, diff("Demo/Frozen/C.lean", "a", "b"))["ok"]
    assert not check_patch(t, diff("Elsewhere/D.lean", "a", "b"))["ok"]
    v = check_patch(t, diff("Challenges/Main.lean", "a", "b"))
    assert not v["ok"] and v["violations"][0]["rule"] == "protected"
    assert not check_patch(t, diff("lakefile.toml", "a", "b"))["ok"]


def test_signature_preserving_uses_checker(target_dir):
    t = load_target(target_dir / "targets.toml")
    d = diff("Demo/Api/E.lean", "theorem x : A := p", "theorem x : A := q")
    assert not check_patch(t, d)["ok"]                                  # no checker -> violation
    assert check_patch(t, d, signature_check=lambda paths: [])["ok"]
    assert not check_patch(t, d, signature_check=lambda paths: ["Demo.x"])["ok"]


def test_rename_into_downstream_rejected(target_dir):
    t = load_target(target_dir / "targets.toml")
    d = ("diff --git a/Demo/Down/X.lean b/Demo/Down/Y.lean\nsimilarity index 100%\n"
         "rename from Demo/Down/X.lean\nrename to Demo/Down/Y.lean\n")
    assert not check_patch(t, d)["ok"]
