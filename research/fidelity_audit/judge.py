"""로컬 LLM을 심판으로 써서 명제마다 '오류일 확률'을 매긴다 (GPU).

생성은 하지 않고, 프롬프트 끝에서 다음 토큰이 Yes인지 No인지의 확률만 본다.
그래서 모델 하나에 3천여 개를 한 번씩 forward 하면 끝난다.

사용:
  python judge.py --data data/pnv.jsonl --model Qwen/Qwen2.5-7B-Instruct --out scores/qwen7b.jsonl
  python judge.py ... --variant strict      # 프롬프트를 바꿔 다른 '검토자'를 만든다
"""
import argparse
import json
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from data import read_jsonl

SYSTEM = "You are an expert in Lean 4 and Mathlib. You check whether a formal statement says exactly what an informal math statement says."

VARIANTS = {
    "plain": (
        "Informal statement:\n{informal}\n\nLean 4 statement:\n{formal}\n\n"
        "Is the Lean 4 statement a faithful formalization of the informal statement? "
        "Answer Yes or No."
    ),
    "strict": (
        "Informal statement:\n{informal}\n\nLean 4 statement:\n{formal}\n\n"
        "Check every hypothesis and the conclusion. The Lean statement is faithful only if it has no "
        "missing or extra hypotheses, the conclusion is not weaker or stronger, and the types "
        "(for example ℕ vs ℝ, truncated subtraction, division by zero) do not change the meaning.\n"
        "Is the Lean 4 statement faithful? Answer Yes or No."
    ),
}


class YesNoJudge:
    def __init__(self, model_name, dtype="bfloat16", load_4bit=False, max_len=2048, prefix=""):
        # 바로 Yes/No로 시작하지 않는 모델은 답의 앞부분을 미리 채워 준다 (예: Qwen3-14B는 "**Answer:"부터 쓴다)
        self.prefix = prefix
        self.tok = AutoTokenizer.from_pretrained(model_name)
        self.tok.padding_side = "left"
        if self.tok.pad_token is None:
            self.tok.pad_token = self.tok.eos_token
        kw = {"device_map": "auto"}
        if load_4bit:
            from transformers import BitsAndBytesConfig
            kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16)
        else:
            kw["torch_dtype"] = getattr(torch, dtype)
        self.model = AutoModelForCausalLM.from_pretrained(model_name, **kw).eval()
        self.max_len = max_len
        self.yes_ids = self._token_ids(["Yes", " Yes", "yes", " yes"])
        self.no_ids = self._token_ids(["No", " No", "no", " no"])

    def _token_ids(self, words):
        ids = set()
        for w in words:
            t = self.tok.encode(w, add_special_tokens=False)
            if len(t) == 1:
                ids.add(t[0])
        if not ids:
            raise RuntimeError(f"{words} 가 한 토큰으로 안 잘린다. 다른 모델을 쓰거나 _token_ids를 고칠 것")
        return sorted(ids)

    def _prompt(self, rec, variant):
        msgs = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": VARIANTS[variant].format(**rec)}]
        try:
            # Qwen3 계열은 thinking을 꺼야 바로 Yes/No가 나온다
            text = self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)
        except TypeError:
            text = self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        return text + self.prefix

    @torch.no_grad()
    def score(self, recs, variant, batch_size):
        out = []
        for i in range(0, len(recs), batch_size):
            chunk = recs[i:i + batch_size]
            enc = self.tok([self._prompt(r, variant) for r in chunk], return_tensors="pt",
                           padding=True, truncation=True, max_length=self.max_len).to(self.model.device)
            logits = self.model(**enc).logits[:, -1, :].float()
            lp = torch.log_softmax(logits, dim=-1)
            yes = torch.logsumexp(lp[:, self.yes_ids], dim=-1)
            no = torch.logsumexp(lp[:, self.no_ids], dim=-1)
            # Yes/No 두 쪽으로만 다시 정규화. 오류 확률 = P(No)
            p_err = torch.sigmoid(no - yes).cpu().tolist()
            mass = (yes.exp() + no.exp()).cpu().tolist()
            for r, p, m in zip(chunk, p_err, mass):
                out.append({"id": r["id"], "p_err": p, "yesno_mass": m})
            print(f"\r{min(i + batch_size, len(recs))}/{len(recs)}", end="", flush=True)
        print()
        return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--variant", default="plain", choices=list(VARIANTS))
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--load-4bit", action="store_true", help="VRAM이 모자라면")
    ap.add_argument("--limit", type=int, default=0, help="시험 삼아 앞 몇 개만")
    ap.add_argument("--prefix", default="", help='답 앞부분 미리 채우기. 예: --prefix "**Answer:"')
    a = ap.parse_args()

    recs = read_jsonl(a.data)
    if a.limit:
        recs = recs[:a.limit]
    judge = YesNoJudge(a.model, load_4bit=a.load_4bit, prefix=a.prefix)
    rows = judge.score(recs, a.variant, a.batch_size)
    name = f"{a.model.split('/')[-1]}:{a.variant}" + (":prefix" if a.prefix else "")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for r in rows:
            r["judge"] = name
            f.write(json.dumps(r) + "\n")
    low = sum(r["yesno_mass"] < 0.5 for r in rows)
    print(f"저장: {a.out}  (Yes/No 확률 합이 0.5 미만인 항목 {low}개, 많으면 프롬프트가 안 맞는 것)")


if __name__ == "__main__":
    main()
