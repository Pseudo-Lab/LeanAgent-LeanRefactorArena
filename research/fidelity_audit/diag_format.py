"""Yes/No로 바로 답하지 않은 문장에서 모델이 실제로 뭘 쓰기 시작하는지 본다 (GPU).

  python diag_format.py --model meta-llama/Llama-3.1-8B-Instruct --scores scores_cc/llama8b_strict.jsonl
"""
import argparse
import json

import torch

from data import read_jsonl
from judge import YesNoJudge


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--scores", required=True)
    ap.add_argument("--data", default="data/cc.jsonl")
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--tokens", type=int, default=24)
    ap.add_argument("--prefix", default="")
    a = ap.parse_args()

    recs = {r["id"]: r for r in read_jsonl(a.data)}
    low = [x["id"] for x in read_jsonl(a.scores) if x["yesno_mass"] < 0.5][:a.n]
    j = YesNoJudge(a.model, load_4bit=True, prefix=a.prefix)
    for rid in low:
        text = j._prompt(recs[rid], "strict")
        enc = j.tok(text, return_tensors="pt").to(j.model.device)
        with torch.no_grad():
            out = j.model.generate(**enc, max_new_tokens=a.tokens, do_sample=False)
        gen = j.tok.decode(out[0, enc["input_ids"].shape[1]:], skip_special_tokens=True)
        print(f"--- {rid}\n{json.dumps(gen, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
