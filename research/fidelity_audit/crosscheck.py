"""역번역 교차검증 (GPU). Lean Workbook(Ying et al., 2024)의 방식을 따른다.

두 단계를 따로 돌린다. 역번역은 생성이라 느리니 한 번만 만들어 두고, 비교는 모델을 바꿔 가며 여러 번 돌린다.

  1) informalize: LLM이 Lean 명제를 자연어 문제로 되돌린다
     python crosscheck.py informalize --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out back/q14b.jsonl

  2) compare: 원래 문제와 역번역 문제가 같은지 판정한다
     Lean Workbook 기준(기본값): 같은 system prompt로 먼저 차이를 설명하게 한 뒤(원 논문과 같음),
     "Final answer: **" 뒤에서 same/different 확률을 본다. 원 논문은 마지막 단어만 보고 0/1로 판정한다.
     python crosscheck.py compare --data data/pnv.jsonl --back back/q14b.jsonl --model Qwen/Qwen3-14B --load-4bit --out scores/q14b_backtrans.jsonl

compare 결과는 judge.py와 같은 형식(p_err)이라 simulate.py, conformal.py, curve.py에 그대로 넣을 수 있다.
"""
import argparse
import re
import json
from pathlib import Path

import torch

from data import read_jsonl
from judge import YesNoJudge

# Lean Workbook 공개 코드(InternLM/InternLM-Math, leanworkbook/inference_backtranslate.py, Apache-2.0)의 프롬프트 그대로
INFORMALIZE = "Convert the formal statement into natural language:\n```lean\n{formal}\n```"

# 같은 저장소 inference_nli.py의 system prompt 그대로
LW_NLI_SYSTEM = (
    "Please check following two math problems is same or different? Please consider each statement in two problems, "
    "they are different if any statement is different. Please point out any different you found. "
    "Please reply **same** or **different** at the final sentence with bold format."
)

COMPARE = {
    # Lean Workbook의 NLI 기준을 Yes/No 질문으로 바꾼 것
    "leanworkbook": "Problem 1:\n{informal}\nProblem 2:\n{back}",
    "plain": (
        "Statement A:\n{informal}\n\nStatement B:\n{back}\n\n"
        "Do A and B state exactly the same mathematical claim, with the same hypotheses and the same conclusion? "
        "Answer Yes or No."
    ),
}


# 설명 마지막 문단에 굵게 쓴 답("**different**", "**Answer: same**", "**Answer:** **same**")
# "**Same:** Both problems ..."처럼 콜론이 붙은 소제목은 답이 아니다
ANSWER_RE = re.compile(r"(\*\*|answer\s*:?\**\s*)\s*\**\s*(same|different)\b(?!\**\s*:)", re.I)


def own_answer_cut(reason):
    """모델이 설명 끝에 답을 이미 썼으면 그 답 단어가 시작하는 위치, 없으면(잘렸으면) None."""
    last_par = reason.rstrip().rfind("\n\n")
    start = last_par + 2 if last_par >= 0 else 0
    hits = list(ANSWER_RE.finditer(reason, start))
    return hits[-1].start(2) if hits else None


class BackTranslator(YesNoJudge):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        # Lean Workbook 기준은 same/different로 답한다
        self.same_ids = self._first_ids(["same", " same", "Same", " Same"])
        self.diff_ids = self._first_ids(["different", " different", "Different", " Different"])
        if set(self.same_ids) & set(self.diff_ids):
            raise RuntimeError("same과 different의 첫 토큰이 겹친다. --variant plain을 쓸 것")

    def _first_ids(self, words):
        # 한 토큰으로 안 잘리는 단어도 있어서 첫 토큰만 본다 (different -> diff + erent 같은 경우)
        return sorted({self.tok.encode(w, add_special_tokens=False)[0] for w in words})

    def _chat(self, text, with_prefix=False, system=None):
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": text}]
        try:
            out = self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)
        except TypeError:
            out = self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        return out + (self.prefix if with_prefix else "")

    @torch.no_grad()
    def informalize(self, recs, batch_size, max_new_tokens, sink=None):
        outs = []
        for i in range(0, len(recs), batch_size):
            chunk = recs[i:i + batch_size]
            enc = self.tok([self._chat(INFORMALIZE.format(formal=r["formal"])) for r in chunk],
                           return_tensors="pt", padding=True, truncation=True, max_length=self.max_len).to(self.model.device)
            gen = self.model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=False,
                                      pad_token_id=self.tok.pad_token_id)
            batch = [{"id": r["id"], "back": self.tok.decode(g, skip_special_tokens=True).strip()}
                     for r, g in zip(chunk, gen[:, enc["input_ids"].shape[1]:])]
            outs.extend(batch)
            if sink:
                sink(batch)
            print(f"\r역번역 {min(i + batch_size, len(recs))}/{len(recs)}", end="", flush=True)
        print()
        return outs

    @torch.no_grad()
    def _reason(self, prompts, max_new_tokens):
        enc = self.tok(prompts, return_tensors="pt", padding=True, truncation=True,
                       max_length=self.max_len).to(self.model.device)
        gen = self.model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=False,
                                  pad_token_id=self.tok.pad_token_id)
        return [self.tok.decode(g, skip_special_tokens=True).strip() for g in gen[:, enc["input_ids"].shape[1]:]]

    @torch.no_grad()
    def compare(self, pairs, variant, batch_size, reason_tokens=384, sink=None):
        out = []
        lw = variant == "leanworkbook"
        for i in range(0, len(pairs), batch_size):
            chunk = pairs[i:i + batch_size]
            base = [self._chat(COMPARE[variant].format(informal=r["informal"], back=b),
                               with_prefix=not lw, system=LW_NLI_SYSTEM if lw else None)
                    for r, b in chunk]
            reasons = [""] * len(chunk)
            where = [""] * len(chunk)
            if lw:
                # 원 논문처럼 먼저 차이를 설명하게 하고, 그 뒤 답 자리에서 same/different 확률을 본다
                reasons = self._reason(base, reason_tokens)
                prompts = []
                for j, (p, rs) in enumerate(zip(base, reasons)):
                    cut = own_answer_cut(rs)
                    if cut is None:
                        prompts.append(p + rs + "\n\nFinal answer: **")
                        where[j] = "appended"
                    else:
                        # 모델이 이미 답을 썼으면 그 답 단어 바로 앞에서 확률을 본다.
                        # 8B는 답을 쓴 뒤 Final answer를 다시 붙이면 same/different를 반복하지 않는다
                        prompts.append(p + rs[:cut].rstrip())
                        where[j] = "own"
            else:
                prompts = base
            enc = self.tok(prompts, return_tensors="pt", padding=True, truncation=True,
                           max_length=self.max_len + reason_tokens).to(self.model.device)
            lp = torch.log_softmax(self.model(**enc).logits[:, -1, :].float(), dim=-1)
            pos, neg = (self.same_ids, self.diff_ids) if lw else (self.yes_ids, self.no_ids)
            yes = torch.logsumexp(lp[:, pos], dim=-1)
            no = torch.logsumexp(lp[:, neg], dim=-1)
            p_err = torch.sigmoid(no - yes).cpu().tolist()
            mass = (yes.exp() + no.exp()).cpu().tolist()
            batch = []
            for (r, _), p, m, rs, w in zip(chunk, p_err, mass, reasons, where):
                row = {"id": r["id"], "p_err": p, "yesno_mass": m}
                if rs:
                    row["reason"] = rs
                    row["answer_at"] = w
                batch.append(row)
            out.extend(batch)
            if sink:
                sink(batch)
            print(f"\r비교 {min(i + batch_size, len(pairs))}/{len(pairs)}", end="", flush=True)
        print()
        return out


class Appender:
    """결과를 배치마다 바로 파일 끝에 붙인다. 중간에 멈춰도 같은 명령을 다시 돌리면 이미 된 id는 건너뛴다."""

    def __init__(self, path, extra=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.extra = extra or {}
        self.done = set()
        if self.path.exists():
            good = []
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        self.done.add(json.loads(line)["id"])
                        good.append(line if line.endswith("\n") else line + "\n")
                    except (json.JSONDecodeError, KeyError):
                        pass  # 멈출 때 반쯤 쓰다 만 줄은 버리고 다시 만든다
            with open(self.path, "w", encoding="utf-8") as f:
                f.writelines(good)

    def __call__(self, rows):
        with open(self.path, "a", encoding="utf-8") as f:
            for r in rows:
                r.update(self.extra)
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()

    def count_low_mass(self):
        n = 0
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                try:
                    n += json.loads(line).get("yesno_mass", 1) < 0.5
                except json.JSONDecodeError:
                    pass
        return n


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ["informalize", "compare"]:
        p = sub.add_parser(name)
        p.add_argument("--data", required=True)
        p.add_argument("--model", required=True)
        p.add_argument("--out", required=True)
        p.add_argument("--batch-size", type=int, default=8)
        p.add_argument("--load-4bit", action="store_true")
        p.add_argument("--limit", type=int, default=0)
        p.add_argument("--prefix", default="", help='compare에서 답 앞부분 미리 채우기. 예: --prefix "**Answer:"')
    sub.choices["informalize"].add_argument("--max-new-tokens", type=int, default=256)
    sub.choices["compare"].add_argument("--back", required=True, help="informalize 결과 파일")
    sub.choices["compare"].add_argument("--variant", default="leanworkbook", choices=list(COMPARE))
    sub.choices["compare"].add_argument("--reason-tokens", type=int, default=384, help="leanworkbook에서 이유를 쓰게 할 최대 토큰 수")
    a = ap.parse_args()

    recs = read_jsonl(a.data)
    if a.limit:
        recs = recs[:a.limit]
    bt = BackTranslator(a.model, load_4bit=a.load_4bit, prefix=a.prefix)
    short = a.model.split("/")[-1]

    if a.cmd == "informalize":
        sink = Appender(a.out, {"translator": short})
        todo = [r for r in recs if r["id"] not in sink.done]
        print(f"이미 된 것 {len(sink.done)}개, 남은 것 {len(todo)}개")
        bt.informalize(todo, a.batch_size, a.max_new_tokens, sink=sink)
        print(f"저장: {a.out}")
        return

    back = {r["id"]: r for r in read_jsonl(a.back)}
    translator = next(iter(back.values())).get("translator", "unknown")
    sink = Appender(a.out, {"judge": f"backtrans[{translator}->{short}:{a.variant}]"})
    pairs = [(r, back[r["id"]]["back"]) for r in recs if r["id"] in back and r["id"] not in sink.done]
    missing = sum(r["id"] not in back for r in recs)
    if missing:
        print(f"[경고] 역번역이 없는 항목 {missing}개는 건너뜀")
    print(f"이미 된 것 {len(sink.done)}개, 남은 것 {len(pairs)}개")
    bt.compare(pairs, a.variant, a.batch_size, a.reason_tokens, sink=sink)
    print(f"저장: {a.out}  (답 토큰 확률 합이 0.5 미만인 항목 {sink.count_low_mass()}개, 많으면 프롬프트가 모델과 안 맞는 것)")


if __name__ == "__main__":
    main()
