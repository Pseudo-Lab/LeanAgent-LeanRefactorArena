"""FormalRx (Wang et al., ICML 2026) verifier를 judge로 쓴다 (GPU).

FormalRx는 Claude-Sonnet-4가 오류를 주입해 만든 합성 오류 약 5만 개로 Qwen3를 fine-tuning한 모델이다.
"생성모델이 만든 합성 오류로 학습한 judge"가 사람이 라벨링한 실제 오류(ProofNetVerif)에서 얼마나 정보를 주는지 본다.

모델: Hugging Face LARK-Lab/FormalRx-8b, FormalRx-4b, FormalRx-1.7B (라이선스 표기 없음)
프롬프트: 논문 LaTeX 원본 subsections/appendixI.tex "Diagnostic Annotation Prompt for Training and Evaluation"을
  그대로 옮겼다. LaTeX 서식(\\textbf, compactitem)만 평문으로 바꿨다.
  논문은 이 프롬프트를 system에, 원문과 Lean 명제를 user에 넣는다고만 쓰고(ShareGPT 형식, 부록 A.3) user 메시지의
  정확한 모양은 밝히지 않는다. 부록 예시의 "Informal Problem", "Formal Statement" 제목을 따라 user 메시지를 만들었다.

점수: 모델 답변을 "[ANSWER_BEGIN]\\nSemantic Alignment:"까지 채워 두고 다음 토큰이 Misaligned일 확률을 본다.
  p_err = P(Misaligned) / (P(Aligned) + P(Misaligned))

사용:
  python formalrx_judge.py --data data/pnv.jsonl --model LARK-Lab/FormalRx-8b --out scores/frx8b.jsonl --limit 40
  python formalrx_judge.py --data data/pnv.jsonl --model LARK-Lab/FormalRx-8b --out scores/frx8b.jsonl
  합성 오류(FormalRx-Test)에도 돌려 두면 합성과 실제의 점수 분포 차이(Wasserstein)를 잴 수 있다:
  python formalrx_judge.py prep-test --out data/frx_test.jsonl
  python formalrx_judge.py --data data/frx_test.jsonl --model LARK-Lab/FormalRx-8b --out scores/frx8b_on_frxtest.jsonl
중간에 끊겨도 같은 명령으로 이어서 돈다.
"""
import argparse
import json
import sys

import numpy as np
import torch

from crosscheck import Appender, BackTranslator
from data import read_jsonl
from judge import YesNoJudge

FRX_SYSTEM = """Role: You are an expert in evaluating alignment between informal mathematical problems and formal Lean4 statements.

Task:
- Determine if the formal statement correctly represents the informal problem
- If misaligned, identify the error type and location

Output format (strictly follow):

[ANSWER_BEGIN]
Semantic Alignment: [Aligned/Misaligned]
Error Type: ["exact error type name from list" or "N/A"]
Error Location: ["minimal code snippet" or "N/A"]
Corrected Statement:
[Complete corrected formal statement]
[ANSWER_END]

---

Valid Error Types (MUST use exact names):

Semantic-Critical Error: Quantifier Strengthening, Quantifier Weakening, Logical Connective Misuse, Object Type Error, Function Confusion, Coefficient/Constant Error, Partial Order Confusion, Operator Confusion, Index/Subscript Error, Exponent/Power Error, Infinity Misinterpretation, Extremum Concept Error, Cardinality Error, Unit Confusion, Integration/Differentiation Confusion, Geometric Relationship/Object Error

Implementation Error: Truncation Error, Operator Precedence Error

Constraint Error: Positivity Constraint Error, Bound Constraint Error, Domain Constraint Error, Variable Constraint Error, Range Shift, Range Error, Missing Premise, Redundant Premise, Incorrect Premise, Conclusion Error, Auxiliary Construction Error

Critical Requirements:
- Output ONLY exact error type name (e.g., "Quantifier Strengthening")
- DO NOT include category prefixes, IDs, or modifications
- If Aligned, use "N/A" for Error Type

---

Output Field Guidelines:

Semantic Alignment: "Aligned" if correct; "Misaligned" if error exist

Error Type: Exact name from list above, or "N/A" if aligned

Error Location: Minimal code snippet containing error; use premise section/goal section for missing items; "N/A" if aligned

Corrected Statement: If aligned, output original as-is; if misaligned, output complete corrected Lean4 statement"""

FRX_USER = "Informal Problem:\n{informal}\n\nFormal Statement:\n{formal}"
ANSWER_HEAD = "[ANSWER_BEGIN]\nSemantic Alignment:"


class FormalRxJudge(BackTranslator):
    def __init__(self, *args, **kw):
        # same/different는 안 쓰니 BackTranslator의 확인은 건너뛰고 _first_ids, _chat만 빌려 쓴다
        YesNoJudge.__init__(self, *args, **kw)
        self.ok_ids = self._first_ids([" Aligned", "Aligned"])
        self.bad_ids = self._first_ids([" Misaligned", "Misaligned"])
        if set(self.ok_ids) & set(self.bad_ids):
            raise ValueError("Aligned와 Misaligned의 첫 토큰이 겹친다")

    @torch.no_grad()
    def judge(self, recs, batch_size, sink):
        for i in range(0, len(recs), batch_size):
            chunk = recs[i:i + batch_size]
            prompts = [self._chat(FRX_USER.format(informal=r["informal"].strip(), formal=r["formal"].strip()),
                                  system=FRX_SYSTEM) + ANSWER_HEAD for r in chunk]
            enc = self.tok(prompts, return_tensors="pt", padding=True, truncation=True,
                           max_length=self.max_len + 64).to(self.model.device)
            lp = torch.log_softmax(self.model(**enc).logits[:, -1, :].float(), dim=-1)
            ok = torch.logsumexp(lp[:, self.ok_ids], -1)
            bad = torch.logsumexp(lp[:, self.bad_ids], -1)
            p_err = torch.sigmoid(bad - ok).cpu().tolist()
            mass = (ok.exp() + bad.exp()).cpu().tolist()
            sink([{"id": r["id"], "p_err": p, "yesno_mass": m} for r, p, m in zip(chunk, p_err, mass)])
            print(f"\r판정 {i + len(chunk)}/{len(recs)}", end="", flush=True)
        print()


def prep_test(out):
    """FormalRx-Test(Apache-2.0)를 pnv.jsonl과 같은 형식으로 바꾼다. error = Misaligned."""
    from datasets import load_dataset
    ds = load_dataset("LARK-Lab/FormalRx-Test", split="test")
    n = 0
    with open(out, "w", encoding="utf-8") as f:
        for r in ds:
            d = r["diagnosis"]
            d = json.loads(d) if isinstance(d, str) else d
            f.write(json.dumps({"id": r["idx"], "informal": r["informal_statement"], "formal": r["formal_statement"],
                                "error": int(str(d["aligned"]).strip().lower() == "misaligned"),
                                "error_type": d.get("error_type")}, ensure_ascii=False) + "\n")
            n += 1
    print(f"저장: {out} ({n}개)")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "prep-test":
        ap = argparse.ArgumentParser()
        ap.add_argument("cmd")
        ap.add_argument("--out", default="data/frx_test.jsonl")
        prep_test(ap.parse_args().out)
        return

    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--load-4bit", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--max-len", type=int, default=3072, help="논문 학습 때 최대 길이")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    recs = read_jsonl(a.data)
    if a.limit:
        recs = recs[:a.limit]
    save = Appender(a.out, {"judge": f"formalrx[{a.model}]"})
    todo = [r for r in recs if r["id"] not in save.done]
    print(f"이미 된 것 {len(recs) - len(todo)}개, 남은 것 {len(todo)}개")
    FormalRxJudge(a.model, load_4bit=a.load_4bit, max_len=a.max_len).judge(todo, a.batch_size, save)

    lab = {r["id"]: r["error"] for r in recs}
    rows = [x for x in read_jsonl(a.out) if x["id"] in lab]
    print(f"저장: {a.out}  (Aligned/Misaligned 확률 합 0.5 미만 {sum(x['yesno_mass'] < 0.5 for x in rows)}개)")
    y = [lab[x["id"]] for x in rows]
    if len(set(y)) == 2:
        from sklearn.metrics import roc_auc_score
        v = [x["p_err"] for x in rows]
        ok = np.mean([s for s, t in zip(v, y) if t == 0])
        bad = np.mean([s for s, t in zip(v, y) if t == 1])
        print(f"p_err: 정상 평균 {ok:.3f} / 오류 평균 {bad:.3f}, AUC {roc_auc_score(y, v):.3f}")


if __name__ == "__main__":
    main()
