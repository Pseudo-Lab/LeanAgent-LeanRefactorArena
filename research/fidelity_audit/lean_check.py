"""ProofNetVerif의 Lean 명제가 타입체크되는지(well-typed) Lean으로 확인한다. 정답 명제는 쓰지 않는다.

실제 감사에서는 정답 형식화가 없으니, 정답과 비교하는 BEq+ 같은 지표는 쓸 수 없다. 그래서 정답 없이도 되는
"이 Lean 명제가 애초에 타입체크되는가"만 본다. 타입체크가 안 되는 명제는 뜻을 따질 것도 없이 오류이므로
(ProofNetVerif도 이런 예측을 모두 오류로 라벨링했다) 사람이 볼 필요가 없는 certified 층이 된다.

Lean 실행은 LeanInteract (Poiroux et al., MIT; ProofNetVerif 저자들의 도구)를 쓰고, 방식은 그 저장소의
examples/beq_plus.py 를 따른다.
  - Lean v4.8.0 + Mathlib (beq_plus.py가 ProofNetVerif에 쓰는 버전)
  - lean4_src_header + clean_last_theorem_string(예측, add_sorry=True) 를 돌려 lean_code_is_valid() 로 판정
속도 때문에 바꾼 것 하나: 명제마다 import Mathlib을 다시 하지 않고, import만 한 환경을 한 번 만들어
session cache에 넣고 나머지 header(open ... 등)와 명제를 그 위에서 돌린다.

id는 data.py와 같은 방식("{split}-{id}-{전체 순번}")으로 만들어 pnv.jsonl과 맞춘다.

사용:
  pip install lean-interact && install-lean      # 처음 한 번
  python lean_check.py --out scores/lean_typecheck.jsonl --limit 20
  python lean_check.py --out scores/lean_typecheck.jsonl
처음 실행할 때 Lean REPL과 Mathlib을 받아 빌드하느라 오래 걸린다. 중간에 끊겨도 같은 명령으로 이어서 돈다.
"""
import argparse
import json
import time

from crosscheck import Appender
from lean_interact import AutoLeanServer, Command, LeanREPLConfig
from lean_interact.interface import LeanError
from lean_interact.project import TempRequireProject
from lean_interact.utils import clean_last_theorem_string


def load_proofnetverif():
    from datasets import load_dataset
    ds = load_dataset("PAug/ProofNetVerif")
    # data.py는 split들을 이어 붙인 뒤 전체 순번을 쓴다 (test 순번은 valid 개수부터 시작)
    i = 0
    for split in ds:
        for row in ds[split]:
            yield {"id": f"{split}-{row['id']}-{i}", "header": row["lean4_src_header"],
                   "pred": row["lean4_prediction"], "correct": bool(row["correct"])}
            i += 1


class TypeChecker:
    def __init__(self, timeout):
        self.timeout = timeout
        self.server = AutoLeanServer(LeanREPLConfig(project=TempRequireProject(lean_version="v4.8.0",
                                                                                require="mathlib"), verbose=True))
        base = self.server.run(Command(cmd="import Mathlib"), add_to_session_cache=True)
        if isinstance(base, LeanError):
            raise RuntimeError(f"import Mathlib 실패: {base}")
        self.env = base.env

    def check(self, header, pred):
        """well_typed: True / False, 또는 시간 초과나 정리 추출 실패는 None."""
        rest = "\n".join(l for l in header.splitlines() if not l.strip().startswith("import"))
        try:
            thm = clean_last_theorem_string(pred, "audit_thm", add_sorry=True)
        except ValueError:
            return False, "theorem extraction failed"
        try:
            out = self.server.run(Command(cmd=rest + "\n\n" + thm, env=self.env), timeout=self.timeout)
        except TimeoutError:
            return None, "timeout"
        if isinstance(out, LeanError):
            return None, out.message[:300]
        ok = out.lean_code_is_valid()
        msg = "" if ok else "; ".join(m.data[:200] for m in out.messages if m.severity == "error")[:600]
        return ok, msg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--pnv", default="data/pnv.jsonl", help="id가 이 파일과 맞는지 확인")
    a = ap.parse_args()

    recs = list(load_proofnetverif())
    try:
        known = {json.loads(l)["id"] for l in open(a.pnv, encoding="utf-8")}
        hit = sum(r["id"] in known for r in recs)
        print(f"pnv.jsonl과 id 일치 {hit}/{len(recs)}")
        if hit < len(recs):
            print("id가 다 맞지 않는다. 멈추고 확인할 것")
    except FileNotFoundError:
        pass
    if a.limit:
        recs = recs[:a.limit]
    save = Appender(a.out, {"judge": "lean_typecheck[v4.8.0]"})
    todo = [r for r in recs if r["id"] not in save.done]
    print(f"이미 된 것 {len(recs) - len(todo)}개, 남은 것 {len(todo)}개")
    tc = TypeChecker(a.timeout)
    t0 = time.time()
    for k, r in enumerate(todo, 1):
        ok, msg = tc.check(r["header"], r["pred"])
        # p_err: 타입체크 실패면 1, 통과면 0, 판정 못 하면 0.5 (curve.py, design.py에 그대로 넣을 수 있게)
        p = 0.5 if ok is None else (0.0 if ok else 1.0)
        save([{"id": r["id"], "p_err": p, "well_typed": ok, "msg": msg}])
        if k % 20 == 0 or k == len(todo):
            print(f"\r타입체크 {len(recs) - len(todo) + k}/{len(recs)}  ({(time.time() - t0) / k:.1f}초/개)", end="", flush=True)
    print()

    rows = {x["id"]: x for x in map(json.loads, open(a.out, encoding="utf-8"))}
    lab = {r["id"]: r["correct"] for r in recs}
    bad = [i for i in lab if rows.get(i, {}).get("well_typed") is False]
    unk = [i for i in lab if rows.get(i, {}).get("well_typed") is None]
    print(f"타입체크 실패 {len(bad)}개 (그중 사람 라벨이 '맞음'인 것 {sum(lab[i] for i in bad)}개), 판정 못 함 {len(unk)}개")


if __name__ == "__main__":
    main()
