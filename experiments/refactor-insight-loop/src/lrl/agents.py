"""Layer 2 — the four LLM roles and how they are run.

Scopes are enforced physically, not by prompt:
  * the Planner, Distiller and Auditor have read-only tools and write nothing; their outputs come
    back as `<<<FILE name>>> ... <<<END>>>` blocks, and only whitelisted names per role are written
    (by the orchestrator, outside the agent);
  * the Critic and Ranker get no tools at all: their inputs are inlined and they run in an empty
    temporary directory;
  * the Refactorer may edit only `editable` / permitted downstream globs, and can call the gate only
    through a budgeted wrapper.
"""
from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .util import run_argv

FILE_BLOCK = re.compile(r"<<<FILE ([A-Za-z0-9_.-]+)>>>\n(.*?)\n?<<<END>>>", re.S)

READ_ONLY = ["Read", "Grep", "Glob"]
ALWAYS_DENIED = ["WebFetch", "WebSearch", "Task", "NotebookEdit"]
WRITE_TOOLS = ["Edit", "Write", "MultiEdit"]

OUTPUTS = {
    "planner": {"skeleton.md", "proposals.jsonl"},
    "refactorer": {"note.md"},
    "critic": {"review.json"},
    "ranker": {"ranking.json"},
    "distiller": {"ESSENCE.md"},
    "auditor": {"audit.md"},
}


def tools_for(role: str, editable_globs: list[str], oracle_cmd: str | None = None) -> list[str]:
    if role in ("critic", "ranker"):
        return []
    if role == "planner":
        return READ_ONLY + ([f"Bash({oracle_cmd})"] if oracle_cmd else [])
    if role in ("distiller", "auditor"):
        return list(READ_ONLY)
    if role == "refactorer":
        scoped = [f"{t}({g})" for g in editable_globs for t in ("Edit", "Write", "MultiEdit")]
        return READ_ONLY + scoped + ["Bash(lake build:*)", "Bash(lake env lean:*)", "Bash(.lrl/bin/gate)"]
    raise ValueError(role)


def parse_files(text: str, role: str) -> dict[str, str]:
    allowed = OUTPUTS[role]
    return {name: body for name, body in FILE_BLOCK.findall(text or "") if name in allowed}


@dataclass
class AgentResult:
    text: str
    files: dict[str, str]
    raw: str
    rc: int


class ClaudeCodeRunner:
    """Runs one fresh `claude -p` process per invocation (Claude Code headless)."""

    def __init__(self, claude_bin: str = "claude", model: str | None = None, timeout: int = 3600):
        self.bin, self.model, self.timeout = claude_bin, model, timeout

    def argv(self, prompt: str, tools: list[str]) -> list[str]:
        denied = list(ALWAYS_DENIED)
        if not any(t.startswith("Bash(") for t in tools):
            denied.append("Bash")
        if not any(t.split("(")[0] in WRITE_TOOLS for t in tools):
            denied += WRITE_TOOLS
        if not tools:
            denied += READ_ONLY
        argv = [self.bin, "-p", prompt, "--output-format", "json", "--disallowedTools", ",".join(denied)]
        if tools:
            argv += ["--allowedTools", ",".join(tools)]
        if self.model:
            argv += ["--model", self.model]
        return argv

    def run(self, role: str, key: str, prompt: str, cwd: Path | None, tools: list[str]) -> AgentResult:
        if not tools or cwd is None:
            with tempfile.TemporaryDirectory(prefix=f"lrl-{role}-") as td:   # nothing to read
                p = run_argv(self.argv(prompt, tools), Path(td), timeout=self.timeout)
        else:
            p = run_argv(self.argv(prompt, tools), cwd, timeout=self.timeout)
        try:
            text = json.loads(p.out).get("result", "")
        except json.JSONDecodeError:
            text = p.out
        return AgentResult(text, parse_files(text, role), p.out, p.rc)


class ReplayRunner:
    """Deterministic stand-in for tests and reproduction: answers from a fixtures directory.

    fixtures/<role>/<key>.txt   -> agent text (may contain <<<FILE>>> blocks)
    fixtures/refactorer/<key>.diff -> applied with `git apply` in the worktree
    Missing critic/ranker fixtures default to PASS / tie.
    """

    def __init__(self, fixtures: Path):
        self.fx = Path(fixtures)
        self.calls: list[tuple[str, str, list[str]]] = []

    def run(self, role: str, key: str, prompt: str, cwd: Path | None, tools: list[str]) -> AgentResult:
        self.calls.append((role, key, tools))
        if role == "refactorer":
            d = self.fx / "refactorer" / f"{key}.diff"
            if d.exists() and cwd is not None:
                p = run_argv(["git", "apply", "--index", str(d.resolve())], cwd)
                return AgentResult("applied" if p.rc == 0 else p.out, {}, p.out, p.rc)
            return AgentResult("no fixture", {}, "", 1)
        f = self.fx / role / f"{key}.txt"
        if f.exists():
            text = f.read_text()
        elif role == "critic":
            text = ('<<<FILE review.json>>>\n{"verdict": "PASS", "checklist": {"mechanism_hidden": false, '
                    '"naming_consistent": true, "documentary_deleted": false}, "reason": "replay default"}\n<<<END>>>')
        elif role == "ranker":
            text = '<<<FILE ranking.json>>>\n{"winner": "tie", "reason": "replay default"}\n<<<END>>>'
        else:
            text = ""
        return AgentResult(text, parse_files(text, role), text, 0)


def make_runner(target, fixtures: Path | None = None):
    if target.agents.runner == "replay" or fixtures is not None:
        return ReplayRunner(fixtures or Path("fixtures"))
    return ClaudeCodeRunner(target.agents.claude_bin, target.agents.model, target.budget.agent_timeout_secs)
