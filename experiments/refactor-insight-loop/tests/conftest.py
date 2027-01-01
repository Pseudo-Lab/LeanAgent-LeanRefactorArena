import subprocess
import textwrap
from pathlib import Path

import pytest

CHALLENGE = textwrap.dedent("""\
    import Mathlib.Data.Nat.Basic
    namespace Demo
    open Nat
    theorem main_theorem (n : ℕ) : n + 0 = n := by
      sorry
    end Demo
    """)


def write_target(root: Path, extra: str = "", sha: str | None = None) -> Path:
    from lrl.util import sha256_file
    (root / "Challenges").mkdir(parents=True, exist_ok=True)
    ch = root / "Challenges" / "Main.lean"
    ch.write_text(CHALLENGE)
    (root / "Demo" / "Topic").mkdir(parents=True, exist_ok=True)
    (root / "Demo" / "Down").mkdir(parents=True, exist_ok=True)
    cfg = root / "targets.toml"
    cfg.write_text(textwrap.dedent(f"""\
        [project]
        build_targets = ["Demo"]
        src_dirs = ["Demo/Topic"]
        [[frozen_contracts]]
        challenge_file = "Challenges/Main.lean"
        challenge_sha256 = "{sha or sha256_file(ch)}"
        theorem = "Demo.main_theorem"
        solution_module = "Demo.Topic.Main"
        [scope_policies]
        editable = ["Demo/Topic/**"]
        downstream_compat = [
          {{ glob = "Demo/Down/**", rule = "type_ascription_only" }},
          {{ glob = "Demo/Frozen/**", rule = "readonly" }},
          {{ glob = "Demo/Api/**", rule = "signature_preserving" }},
        ]
        """) + extra)
    return cfg


@pytest.fixture
def target_dir(tmp_path):
    write_target(tmp_path)
    return tmp_path


@pytest.fixture
def git_repo(tmp_path):
    write_target(tmp_path)
    (tmp_path / "Demo" / "Topic" / "Main.lean").write_text("theorem a : True := trivial\n")
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-qm", "init"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path
