"""역번역 교차검증 (GPU).

명제를 직접 보고 판정하는 심판과 다른 각도에서 한 번 더 본다.
  1) LLM이 Lean 명제를 자연어로 다시 옮긴다 (Lean -> 자연어)
  2) 원래 문제와 역번역 문장이 같은 주장인지 Yes/No 확률을 본다
직접 판정과 틀리는 방식이 달라서, 둘을 합치면 한쪽만 쓸 때보다 나을 수 있다.

사용:
  python crosscheck.py --data data/pnv.jsonl --model Qwen/Qwen2.5-3B-Instruct --out scores/q3b_backtrans.jsonl
"""
import argparse
import json
from pathlib import Path

import torch

from data import read_jsonl
from judge import YesNoJudge

INFORMALIZE = (
    "Translate this Lean 4 theorem statement into one precise English sentence. "
    "Keep every hypothesis and the exact conclusion, including types such as natural numbers or reals. "
    "Do not prove it.\n\n{formal}\n\nEnglish statement:"
)

COMPARE = (
    "Statement A:\n{informal}\n\nStatement B:\n{back}\n\n"
    "Do A and B state exactly the same mathematical claim, with the same hypotheses and the same conclusion? "
    "Answer Yes or No."
)


class BackTranslator(YesNoJudge):
    def _chat(self, text):
        msgs = [{"role": "user", "content": text}]
        try:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)
        except TypeError:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)

    @torch.no_grad()
    def informalize(self, recs, batch_size, max_new_tokens=200):
        outs = []
        for i in range(0, len(recs), batch_size):
            chunk = recs[i:i + batch_size]
            enc = self.tok([self._chat(INFORMALIZE.format(formal=r["formal"])) for r in chunk],
                           return_tensors="pt", padding=True, truncation=True, max_length=self.max_len).to(self.model.device)
            gen = self.model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=False,
                                      pad_token_id=self.tok.pad_token_id)
            for g in gen[:, enc["input_ids"].shape[1]:]:
                outs.append(self.tok.decode(g, skip_special_tokens=True).strip())
            print(f"\r역번역 {min(i + batch_size, len(recs))}/{len(recs)}", end="", flush=True)
        print()
        return outs

    @torch.no_grad()
    def compare(self, recs, backs, batch_size):
        out = []
        for i in range(0, len(recs), batch_size):
            chunk = list(zip(recs[i:i + batch_size], backs[i:i + batch_size]))
            prompts = [self._chat(COMPARE.format(informal=r["informal"], back=b)) for r, b in chunk]
            enc = self.tok(prompts, return_tensors="pt", padding=True, truncation=True,
                           max_length=self.max_len).to(self.model.device)
            lp = torch.log_softmax(self.model(**enc).logits[:, -1, :].float(), dim=-1)
            yes = torch.logsumexp(lp[:, self.yes_ids], dim=-1)
            no = torch.logsumexp(lp[:, self.no_ids], dim=-1)
            for (r, b), p in zip(chunk, torch.sigmoid(no - yes).cpu().tolist()):
                out.append({"id": r["id"], "p_err": p, "back": b})
            print(f"\r비교 {min(i + batch_size, len(recs))}/{len(recs)}", end="", flush=True)
        print()
        return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--load-4bit", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    recs = read_jsonl(a.data)
    if a.limit:
        recs = recs[:a.limit]
    bt = BackTranslator(a.model, load_4bit=a.load_4bit)
    backs = bt.informalize(recs, a.batch_size)
    rows = bt.compare(recs, backs, a.batch_size)
    name = f"{a.model.split('/')[-1]}:backtrans"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for r in rows:
            r["judge"] = name
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"저장: {a.out}")


if __name__ == "__main__":
    main()
