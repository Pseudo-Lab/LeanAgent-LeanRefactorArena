"""`lrl` command line.

  lrl check-config --config targets.toml [--root DIR]
  lrl hash FILE                                   sha256 for challenge_sha256
  lrl gate     --config ... [--root DIR] [--json OUT] [--no-replay] [--skip-build]
  lrl analyze  --config ... [--root DIR] --json OUT
  lrl oracle   --config ... [--json OUT]
  lrl integrate --config ... --round-dir DIR --round K --ledger FILE
  lrl run      --config ... --run-dir DIR [--rounds K] [--phase3] [--replay-fixtures DIR] [--no-oracle]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import analyzer, gate, oracle
from .agents import make_runner
from .config import ConfigError, load_target
from .integrate import integrate_round
from .ledger import Ledger
from .orchestrator import Orchestrator
from .util import sha256_file


def _target(a):
    return load_target(Path(a.config), root=Path(a.root) if a.root else None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="lrl", description="Lean Refactor & Insight Loop (v2.1)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--config", required=True)
        p.add_argument("--root")

    p = sub.add_parser("check-config"); common(p)
    p = sub.add_parser("hash"); p.add_argument("file")
    p = sub.add_parser("gate"); common(p)
    p.add_argument("--json"); p.add_argument("--no-replay", action="store_true")
    p.add_argument("--skip-build", action="store_true")
    p = sub.add_parser("analyze"); common(p); p.add_argument("--json", required=True)
    p = sub.add_parser("oracle"); common(p); p.add_argument("--json")
    p = sub.add_parser("integrate"); common(p)
    p.add_argument("--round-dir", required=True); p.add_argument("--round", type=int, required=True)
    p.add_argument("--ledger", required=True)
    p = sub.add_parser("run"); common(p)
    p.add_argument("--run-dir", required=True); p.add_argument("--rounds", type=int)
    p.add_argument("--phase3", action="store_true"); p.add_argument("--replay-fixtures")
    p.add_argument("--no-oracle", action="store_true"); p.add_argument("--no-distill", action="store_true")
    p.add_argument("--parallel", type=int, default=3)
    a = ap.parse_args(argv)

    try:
        if a.cmd == "hash":
            print(sha256_file(Path(a.file)))
            return 0
        t = _target(a)
        if a.cmd == "check-config":
            errs = t.check_contract_hashes()
            print(json.dumps({"ok": not errs, "errors": errs, "root": str(t.root)}))
            return 0 if not errs else 1
        if a.cmd == "gate":
            r = gate.run_gate(t, skip_build=a.skip_build, replay=not a.no_replay)
            if a.json:
                gate.dump(r, Path(a.json))
            print(json.dumps(gate.summary(r)))
            return 0 if r["accept"] else 1
        if a.cmd == "analyze":
            m = analyzer.analyze(t)
            Path(a.json).write_text(json.dumps(m, indent=1))
            print(json.dumps({"decls": len(m.get("decls", [])), "error": m.get("error", "")[:200]}))
            return 0 if "error" not in m else 1
        if a.cmd == "oracle":
            r = oracle.run_oracle(t)
            if r is None:
                print('{"oracle": "none"}')
                return 0
            if a.json:
                Path(a.json).write_text(json.dumps(r, indent=1))
            print(json.dumps({"accept": r["accept"], "checks": len(r["checks"]),
                              "uncovered": r["uncovered_checks"]}))
            return 0 if r["accept"] else 1
        if a.cmd == "integrate":
            merged = integrate_round(t, Path(a.round_dir), Ledger(Path(a.ledger)), a.round)
            print(json.dumps({"merged": merged}))
            return 0
        if a.cmd == "run":
            runner = make_runner(t, Path(a.replay_fixtures) if a.replay_fixtures else None)
            o = Orchestrator(t, Path(a.run_dir), runner, parallel=a.parallel, use_oracle=not a.no_oracle)
            r = o.run(a.rounds, phase3=a.phase3, distill=not a.no_distill)
            print(json.dumps(r, ensure_ascii=False))
            return 0 if r["ok"] else 1
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
