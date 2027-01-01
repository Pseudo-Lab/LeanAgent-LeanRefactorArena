from lrl.agents import ClaudeCodeRunner, ReplayRunner, parse_files, tools_for


def test_parse_files_whitelist():
    txt = "<<<FILE review.json>>>\n{}\n<<<END>>>\n<<<FILE evil.lean>>>\nx\n<<<END>>>"
    assert parse_files(txt, "critic") == {"review.json": "{}"}
    assert parse_files(txt, "planner") == {}


def test_tool_scopes():
    assert tools_for("critic", []) == [] and tools_for("ranker", []) == []
    pl = tools_for("planner", [], "python3 -I .lrl/oracle/o.py")
    assert not any(t.startswith(("Edit", "Write", "MultiEdit")) for t in pl)
    assert "Bash(python3 -I .lrl/oracle/o.py)" in pl
    au = tools_for("auditor", [])
    assert set(au) == {"Read", "Grep", "Glob"}
    rf = tools_for("refactorer", ["Demo/Topic/**"])
    assert "Edit(Demo/Topic/**)" in rf and "Edit" not in rf and "Bash(.lrl/bin/gate)" in rf


def test_claude_argv_denies_by_default():
    r = ClaudeCodeRunner()
    argv = r.argv("prompt", [])
    denied = argv[argv.index("--disallowedTools") + 1].split(",")
    assert {"Bash", "Edit", "Write", "Read", "WebFetch"} <= set(denied) and "--allowedTools" not in argv
    argv = r.argv("p", tools_for("auditor", []))
    denied = argv[argv.index("--disallowedTools") + 1].split(",")
    assert "Bash" in denied and "Write" in denied and "Read" not in denied
    argv = r.argv("p", tools_for("refactorer", ["A/**"]))
    denied = argv[argv.index("--disallowedTools") + 1].split(",")
    assert "Bash" not in denied and "Edit" not in denied


def test_replay_defaults(tmp_path):
    r = ReplayRunner(tmp_path)
    assert r.run("critic", "x", "", None, []).files["review.json"].count("PASS") == 1
    assert '"tie"' in r.run("ranker", "x", "", None, []).files["ranking.json"]
