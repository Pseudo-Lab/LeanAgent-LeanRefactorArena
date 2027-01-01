"""생성 없이 확률만으로 Lean 명제와 원래 문제가 같은 뜻인지 점수를 매긴다.

점수는 Holtzman et al. (EMNLP 2021) "Surface Form Competition"의 domain-conditional PMI를 따른다.
  PMI_DC(x; y) = log p(x | y, 과제 문장) - log p(x | 과제 문장만)
원 논문은 객관식 보기 x 중 답을 고를 때 "보기 자체가 흔한 표현이라 확률이 높은" 효과를 빼려고 쓴다.
여기서는 x와 y가 원문 문제와 Lean 명제다.
  pmi_nl   = [log p(원문 | Lean) - log p(원문 | "자연어 문제를 써라")] / 원문 토큰 수
  pmi_lean = [log p(Lean | 원문) - log p(Lean | "Lean 명제를 써라")] / Lean 토큰 수
조건부 쪽 과제 문장은 Lean Workbook 역번역 프롬프트와 그 반대 방향이다.
뜻이 맞는 쌍이면 서로를 잘 설명하니 PMI가 크다. 평균 PMI는 I(X;Y) = E_y KL(p(x|y) || p(x))의 추정치.

비교용으로 FormalAlign (Lu et al., ICLR 2025)의 certainty score도 같이 낸다 (추가 계산 없음).
  V_cer = exp( (1/n) sum_j log p(FL_j | FL_<j, NL) )  = 위 log p(Lean | 원문)을 토큰 평균해 exp
FormalAlign은 여기에 fine-tuning한 모델의 hidden state 유사도(V_sim)를 더하는데, 그 모델과 학습 코드는
공개 저장소(rookie-joe/FormalAlign)에 없어서 V_cer만 쓴다.

Surface Form Competition 코드(peterwestuw/surface-form-competition)에는 라이선스 파일이 없어서 그대로 복사하지 않았다.
cross_entropy_list()와 같은 방식(응답 밖은 label -100, F.cross_entropy 합)으로 다시 썼다.

사용:
  python pmi.py score  --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out pmi/q14b.jsonl --limit 20
  python pmi.py score  --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out pmi/q14b.jsonl
  python pmi.py export --raw pmi/q14b.jsonl --tag q14b --outdir scores
score는 중간에 끊겨도 같은 명령으로 이어서 돈다. 끝나면 export가 자동으로 한 번 돈다.
export가 만드는 파일 (curve.py, design.py 입력 형식):
  scores/q14b_pmi_nl.jsonl, q14b_pmi_lean.jsonl, q14b_pmi_both.jsonl, q14b_formalalign_cer.jsonl
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer

from crosscheck import Appender
from data import read_jsonl

NL_COND = "Convert the formal statement into natural language:\n```lean\n{formal}\n```"
NL_BASE = "Write a math problem statement in natural language."
LEAN_COND = "Formalize the following math problem as a Lean 4 theorem statement using Mathlib:\n{informal}"
LEAN_BASE = "Write a Lean 4 theorem statement using Mathlib."


class PMIScorer:
    def __init__(self, model_name, load_4bit=False, max_len=2048):
        self.tok = AutoTokenizer.from_pretrained(model_name)
        if self.tok.pad_token is None:
            self.tok.pad_token = self.tok.eos_token
        kw = {"device_map": "auto"}
        if load_4bit:
            from transformers import BitsAndBytesConfig
            kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16)
        else:
            kw["torch_dtype"] = torch.bfloat16
        self.model = AutoModelForCausalLM.from_pretrained(model_name, **kw).eval()
        self.max_len = max_len

    def _prompt(self, user):
        msgs = [{"role": "user", "content": user}]
        try:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)
        except TypeError:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)

    def _encode(self, user, answer):
        # 프롬프트와 응답을 따로 토큰화해서 붙여야 응답 토큰 위치가 정확하다
        p = self.tok(self._prompt(user), add_special_tokens=False)["input_ids"]
        a = self.tok(answer, add_special_tokens=False)["input_ids"]
        keep = max(1, self.max_len - len(a))
        p = p[-keep:]
        return p + a, len(p), len(a)

    @torch.no_grad()
    def logprob(self, pairs, batch_size):
        """pairs: [(user, answer)]. 응답 토큰 log p 합과 토큰 수.
        Surface Form Competition의 cross_entropy_list와 같은 방식: 응답 밖 위치는 label -100으로 빼고 CE를 더한다."""
        enc = [self._encode(u, a) for u, a in pairs]
        out = [None] * len(enc)
        order = sorted(range(len(enc)), key=lambda i: len(enc[i][0]))
        dev = self.model.device
        for s in range(0, len(order), batch_size):
            idx = order[s:s + batch_size]
            L = max(len(enc[i][0]) for i in idx)
            ids = torch.full((len(idx), L), self.tok.pad_token_id, dtype=torch.long)
            att = torch.zeros((len(idx), L), dtype=torch.long)
            labels = torch.full((len(idx), L), -100, dtype=torch.long)
            for r, i in enumerate(idx):
                x, p_len, a_len = enc[i]
                ids[r, :len(x)] = torch.tensor(x)
                att[r, :len(x)] = 1
                labels[r, p_len:p_len + a_len] = ids[r, p_len:p_len + a_len]
            logits = self.model(input_ids=ids.to(dev), attention_mask=att.to(dev)).logits[:, :-1].float()
            ce = F.cross_entropy(logits.reshape(-1, logits.shape[-1]), labels[:, 1:].reshape(-1).to(dev),
                                 reduction="none").view(len(idx), L - 1).sum(1)
            for r, i in enumerate(idx):
                out[i] = (-float(ce[r]), enc[i][2])
        return out

    def score(self, recs, batch_size):
        pairs = []
        for r in recs:
            lean = "```lean\n" + r["formal"].strip() + "\n```"
            nl = r["informal"].strip()
            pairs += [(NL_COND.format(formal=r["formal"].strip()), nl), (NL_BASE, nl),
                      (LEAN_COND.format(informal=nl), lean), (LEAN_BASE, lean)]
        lps = self.logprob(pairs, batch_size)
        rows = []
        for k, r in enumerate(recs):
            (nc, nl_len), (nb, _), (lc, lean_len), (lb, _) = lps[4 * k:4 * k + 4]
            rows.append({"id": r["id"], "nl_cond": nc, "nl_base": nb, "nl_len": nl_len,
                         "lean_cond": lc, "lean_base": lb, "lean_len": lean_len,
                         "pmi_nl": (nc - nb) / nl_len, "pmi_lean": (lc - lb) / lean_len,
                         "cer": math.exp(lc / lean_len)})
        return rows


def export(raw_path, tag, outdir, model_name=""):
    """점수가 작을수록 오류일 가능성이 높으니, 점수의 역순위를 0~1로 바꿔 p_err로 쓴다.
    순위는 라벨 없이 전체 명제의 점수만으로 정하므로 design-based 추정에 써도 된다.
    raw 파일의 log p 합에서 다시 계산하므로 예전 버전으로 만든 raw도 그대로 쓸 수 있다."""
    rows = read_jsonl(raw_path)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    def pct(v):
        r = np.argsort(np.argsort(-np.asarray(v), kind="stable"), kind="stable")
        return (r + 1) / len(v)

    pmi_nl = [(x["nl_cond"] - x["nl_base"]) / x["nl_len"] for x in rows]
    pmi_lean = [(x["lean_cond"] - x["lean_base"]) / x["lean_len"] for x in rows]
    cer = [float(np.exp(x["lean_cond"] / x["lean_len"])) for x in rows]
    nl, lean = pct(pmi_nl), pct(pmi_lean)
    for name, p in [("pmi_nl", nl), ("pmi_lean", lean), ("pmi_both", (nl + lean) / 2),
                    ("formalalign_cer", pct(cer))]:
        path = outdir / f"{tag}_{name}.jsonl"
        with open(path, "w", encoding="utf-8") as f:
            for x, v in zip(rows, p):
                f.write(json.dumps({"id": x["id"], "p_err": float(v), "judge": f"{name}[{model_name or tag}]"}) + "\n")
        print("저장:", path)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score")
    s.add_argument("--data", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--load-4bit", action="store_true")
    s.add_argument("--out", required=True)
    s.add_argument("--batch-size", type=int, default=8)
    s.add_argument("--chunk", type=int, default=32, help="이 개수마다 파일에 저장")
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--tag", default="", help="export 파일 이름 앞부분. 비우면 --out 파일 이름")
    s.add_argument("--outdir", default="scores")
    e = sub.add_parser("export")
    e.add_argument("--raw", required=True)
    e.add_argument("--tag", required=True)
    e.add_argument("--outdir", default="scores")
    a = ap.parse_args()

    if a.cmd == "export":
        export(a.raw, a.tag, a.outdir)
        return

    recs = read_jsonl(a.data)
    if a.limit:
        recs = recs[:a.limit]
    save = Appender(a.out, {"model": a.model})
    todo = [r for r in recs if r["id"] not in save.done]
    print(f"이미 된 것 {len(recs) - len(todo)}개, 남은 것 {len(todo)}개")
    scorer = PMIScorer(a.model, a.load_4bit)
    for s0 in range(0, len(todo), a.chunk):
        save(scorer.score(todo[s0:s0 + a.chunk], a.batch_size))
        print(f"\rPMI {len(recs) - len(todo) + min(s0 + a.chunk, len(todo))}/{len(recs)}", end="", flush=True)
    print()
    if not a.limit:
        export(a.out, a.tag or Path(a.out).stem, a.outdir, a.model)
    else:
        rows = read_jsonl(a.out)
        lab = {r["id"]: r["error"] for r in recs}
        for k in ["pmi_nl", "pmi_lean", "cer"]:
            ok = [x[k] for x in rows if lab.get(x["id"]) == 0]
            bad = [x[k] for x in rows if lab.get(x["id"]) == 1]
            if ok and bad:
                print(f"{k} 평균: 정상 {np.mean(ok):.3f} / 오류 {np.mean(bad):.3f} (정상이 커야 맞다)")


if __name__ == "__main__":
    main()
