"""noise_gen.py가 만든 명제를 Lean으로 타입체크해서, 컴파일되는 것만 남긴다.

FormalRx도 생성한 명제를 Lean REPL로 컴파일해서 실패한 것은 버렸다 (논문 4절). 이걸 안 하면
Lean 3 문법이나 선언 안 된 변수처럼 문법부터 깨진 명제가 "오류"로 섞여서, probe가 뜻이 아니라 문법을 배운다.

우리 Lean 환경은 v4.8.0 + Mathlib (lean_check.py와 같은 TypeChecker를 그대로 쓴다)이고 FormalRx 씨앗은
v4.24 기준이다. 그래서 씨앗부터 v4.8에서 컴파일되는지 보고, 씨앗이 컴파일되는 경우만 쓴다.
씨앗이 v4.8에서 되면 같은 문제의 생성 명제도 같은 환경에서 비교하는 게 공정하다.

header는 FormalRx 씨앗에 따로 없어서 ProofNetVerif와 같은 open 줄을 붙인다.

사용:
  python gen_lean_filter.py --gen data/noise_gen.jsonl --syn data/frx_test.jsonl \
      --cache scores/noise_gen_lean.jsonl --out data/noise_gen_checked.jsonl
끊겨도 같은 명령으로 이어서 돈다 (cache에 이미 있는 id는 건너뜀).
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from data import read_jsonl
from lean_check import TypeChecker

HEADER = "open BigOperators Real Nat Topology Rat"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", default="data/noise_gen.jsonl")
    ap.add_argument("--syn", default="data/frx_test.jsonl")
    ap.add_argument("--cache", default="scores/noise_gen_lean.jsonl")
    ap.add_argument("--out", default="data/noise_gen_checked.jsonl")
    ap.add_argument("--timeout", type=int, default=60)
    a = ap.parse_args()

    gen = [r for r in read_jsonl(a.gen) if r.get("formal")]
    seeds = {r["id"]: r for r in read_jsonl(a.syn)}
    todo = {}
    for r in gen:
        todo[r["id"]] = r["formal"]
        todo.setdefault(f"{r['seed_id']}::seed", seeds[r["seed_id"]]["formal"])

    cache = Path(a.cache)
    cache.parent.mkdir(parents=True, exist_ok=True)
    done = {}
    if cache.exists():
        for line in cache.read_text(encoding="utf-8").splitlines():
            try:
                x = json.loads(line)
                done[x["id"]] = x
            except json.JSONDecodeError:
                pass
    left = [(i, f) for i, f in todo.items() if i not in done]
    print(f"검사할 명제 {len(todo)}개, 남은 것 {len(left)}개")

    if left:
        tc = TypeChecker(a.timeout)
        with open(cache, "a", encoding="utf-8") as f:
            for k, (i, formal) in enumerate(left):
                ok, msg = tc.check(HEADER, formal)
                x = {"id": i, "well_typed": ok, "msg": msg}
                done[i] = x
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
                f.flush()
                print(f"\r{k + 1}/{len(left)}", end="", flush=True)
        print()

    rows, stat = [], defaultdict(Counter)
    for r in gen:
        seed_ok = done.get(f"{r['seed_id']}::seed", {}).get("well_typed")
        ok = done.get(r["id"], {}).get("well_typed")
        stat[r["level"]]["씨앗 컴파일" if seed_ok else "씨앗 실패"] += 1
        if seed_ok:
            stat[r["level"]]["생성 컴파일" if ok else "생성 실패"] += 1
        rows.append({**{k: v for k, v in r.items() if k != "raw"}, "seed_well_typed": seed_ok, "well_typed": ok,
                     "usable": bool(seed_ok and ok)})
    with open(a.out, "w", encoding="utf-8") as f:
        for x in rows:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")

    print("\n단계별 (씨앗이 v4.8에서 컴파일되는 경우만 생성 명제를 셈)")
    for lv, c in sorted(stat.items()):
        n = c["생성 컴파일"] + c["생성 실패"]
        rate = c["생성 컴파일"] / n if n else float("nan")
        print(f"  {lv:8s} 씨앗 컴파일 {c['씨앗 컴파일']:4d} / 실패 {c['씨앗 실패']:4d} | 생성 컴파일 {c['생성 컴파일']:4d} / {n:4d} ({rate:.0%})")
    print(f"쓸 수 있는 명제 {sum(x['usable'] for x in rows)}개 -> {a.out}")


if __name__ == "__main__":
    main()
