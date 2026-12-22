from lrl.config import load_target
from lrl.gate import make_check_file, parse_axioms, scan_bypass


def test_bypass_scan(target_dir):
    t = load_target(target_dir / "targets.toml")
    (target_dir / "Demo/Topic/Main.lean").write_text(
        "set_option maxHeartbeats 400000 in\n"
        "theorem ok : True := trivial\n"
        "-- a comment mentioning sorry and native_decide is fine\n"
        "/- block comment: axiom foo : False -/\n")
    assert scan_bypass(t, target_dir) == []
    (target_dir / "Demo/Topic/Bad.lean").write_text(
        "set_option debug.skipKernelTC true\n"
        "theorem b : 2 + 2 = 4 := by native_decide\n"
        "axiom cheat : False\n"
        "@[implemented_by foo] def g := 1\n")
    whys = {f["why"].split()[0] for f in scan_bypass(t, target_dir)}
    assert {"debug.skipKernelTC", "native_decide", "axiom", "implemented_by", "set_option"} <= whys


def test_downstream_files_are_scanned_too(target_dir):
    t = load_target(target_dir / "targets.toml")
    (target_dir / "Demo/Down/X.lean").write_text("theorem c : True := by sorry\n")
    assert any(f["why"] == "sorry" for f in scan_bypass(t, target_dir))


def test_check_file_is_root_namespace(target_dir):
    t = load_target(target_dir / "targets.toml")
    src = make_check_file(t, target_dir, 0).read_text()
    assert "namespace" not in src and "open Nat" not in src and "end Demo" not in src
    assert "theorem lrl_frozen_statement (n : ℕ) : n + 0 = n" in src
    assert "exact Demo.main_theorem" in src and "sorry" not in src
    assert src.startswith("import Demo.Topic.Main\nimport Mathlib.Data.Nat.Basic")
    assert src.rstrip().endswith("#print axioms Demo.main_theorem")


def test_parse_axioms():
    assert parse_axioms("'x' depends on axioms: [propext,\n Classical.choice, Quot.sound]") == \
        ["Classical.choice", "Quot.sound", "propext"]
    assert parse_axioms("'x' does not depend on any axioms") == []
    assert parse_axioms("error") is None
