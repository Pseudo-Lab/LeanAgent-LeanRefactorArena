import pytest
from conftest import write_target

from lrl.config import ConfigError, load_target


def test_load_and_hash_ok(target_dir):
    t = load_target(target_dir / "targets.toml")
    assert t.contracts[0].theorem == "Demo.main_theorem"
    assert t.check_contract_hashes() == []
    assert "Challenges/Main.lean" in t.protected_paths and "targets.toml" in t.protected_paths


def test_hash_mismatch_detected(tmp_path):
    write_target(tmp_path, sha="0" * 64)
    assert load_target(tmp_path / "targets.toml").check_contract_hashes()


def test_unknown_rule_rejected(tmp_path):
    cfg = write_target(tmp_path)
    cfg.write_text(cfg.read_text().replace('"readonly"', '"anything_goes"'))
    with pytest.raises(ConfigError):
        load_target(cfg)


def test_oracle_requires_script_and_mutations(tmp_path):
    write_target(tmp_path, extra='[oracle]\nkind = "sympy"\n')
    with pytest.raises(ConfigError):
        load_target(tmp_path / "targets.toml")
    write_target(tmp_path, extra='[oracle]\nkind = "sympy"\nscript = "o.py"\n')
    with pytest.raises(ConfigError):            # mutation_required defaults to true
        load_target(tmp_path / "targets.toml")


def test_example_profile_parses():
    from pathlib import Path
    ex = Path(__file__).parents[1] / "examples" / "abhyankar-sathaye" / "targets.toml"
    t = load_target(ex, root=ex.parent)
    assert t.downstream[0].rule == "type_ascription_only" and t.oracle.kind == "sympy"
