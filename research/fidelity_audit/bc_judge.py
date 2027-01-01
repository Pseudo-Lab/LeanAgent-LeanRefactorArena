"""Beyond Compilation (Zhang et al., 2026)의 faithfulness judge를 로컬 모델로 돌린다 (GPU).

원 코드: github.com/grenadeComing/beyond-compilation, code/judge/judge_gpt.py 의 validate_translation()
  Copyright (c) 2026 Ke Zhang, Patricio Gallardo Candela, Sudhir Murthy, Yi Xie, Zhi Wang, Maziar Raissi
  MIT License. system prompt와 user 메시지 형식은 원문 그대로 가져왔다 (아래 BC_SYSTEM, BC_USER).

원 논문은 GPT-5.2(reasoning effort medium)에게 JSON {"faithful", "grade" 0~10, "thought"}를 받고,
grade 9 이상을 faithful로 본다. 사람 다수결과 91.5% 일치했다고 보고한다.
여기서 바꾼 것:
  - GPT-5.2 대신 로컬 Qwen3. reasoning effort 대신 Qwen3 thinking을 켜고 길이를 --think-tokens로 자른다.
    잘리면 </think>를 붙여 닫는다.
  - JSON을 끝까지 생성하지 않고, '{"faithful": ' 뒤의 true/false 확률과 '"grade": ' 뒤의 0~10 확률을 읽는다.
    p_err = 1 - E[grade]/10 (연속 점수라 동점이 거의 없다), p_err_faithful = P(false)도 같이 저장한다.
  - 아직 Lean이 없어 컴파일 여부를 모르므로 모든 명제에 compile_pass = True를 준다. 즉 뜻만 보고 판정하게 한다.
    ProofNetVerif에는 타입체크가 안 되는 예측도 들어 있고 모두 오류로 라벨링돼 있다 (Poiroux et al., 2025).
    실제 컴파일 결과는 Lean 실험(certified 층)에서 따로 붙인다.

사용:
  python bc_judge.py --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out scores/q14b_bcjudge.jsonl --limit 40
  python bc_judge.py --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out scores/q14b_bcjudge.jsonl
중간에 끊겨도 같은 명령으로 이어서 돈다.
"""
import argparse

import numpy as np
import torch

from crosscheck import Appender, BackTranslator
from data import read_jsonl
from judge import YesNoJudge

BC_SYSTEM = r"""
You are an expert in Lean 4, Mathlib, and mathematics. You are judging TRANSLATION-ONLY.

Input: (1) a natural-language statement, (2) a Lean 4 code snippet, (3) compile_pass boolean.
Your job: decide whether the Lean code, AS A STATEMENT, matches the meaning of the natural-language statement.

Key policy (NOT PICKY):
- If compile_pass = False: the translation is NOT faithful. grade must be 0..3. faithful=false.
- If compile_pass = True: ignore the proof/body entirely (including `by sorry`). Proof completeness is NOT part of the evaluation.
- A translation is faithful if the Lean statement expresses the same mathematical claim as the NL statement.

Auxiliary definitions policy (lenient but not allowing cheating):
- Auxiliary defs/lemmas are allowed if they are reasonable encodings/abbreviations and do not change the meaning.
- However, if the code introduces a clearly vacuous placeholder for a nontrivial concept (e.g. `def X := True`, `:= none`, `:= 0` for something meant to be meaningful), and that placeholder is essential to making the final theorem appear to match, then the translation is NOT faithful.

How to judge meaning (focus):
- Compare the MAIN theorem/definition statement(s) to the NL statement.
- Check quantifiers (∀/∃), logical structure (→/↔/∧/∨), and key hypotheses.
- Check main objects/domains: ℕ/ℤ/ℝ, rings/groups, ZMod n, matrices, etc.
- Small implementation details are OK if the meaning is preserved.

Scoring guide (integer 0..10):
- 0: unrelated.
- 1-3: compile_pass is False OR statement is clearly wrong.
- 4-6: compiles, but meaning is materially different / missing key hypotheses / wrong domain; might be “in the ballpark”.
- 7-8: compiles, mostly matches, but has a noticeable mismatch (e.g. strengthened/weakened in an important way).
- 9: compiles, very close; only tiny mismatch.
- 10: compiles and meaning matches.

Output contract (STRICT):
Return a single JSON object with exactly these fields:
{
  "faithful": true or false,
  "grade": 0..10,
  "thought": "### BEGIN THOUGHT\n<short explanation focusing on statement-level comparison>\n### END THOUGHT"
}
Return ONLY valid JSON. No extra keys. No markdown outside JSON.

""".strip()

BC_USER = "Natural language statement:\n{nl}\n\nLean4 code:\n{lean}\n\nCompilation result: pass = {passed}\n"


class BCJudge(BackTranslator):
    def __init__(self, *args, **kw):
        # same/different는 안 쓰니 BackTranslator의 확인은 건너뛰고 _first_ids, _reason만 빌려 쓴다
        YesNoJudge.__init__(self, *args, **kw)
        self.true_ids = self._first_ids(["true", " true"])
        self.false_ids = self._first_ids(["false", " false"])
        # Qwen은 숫자를 한 자리씩 자른다. 10은 "1" 다음 "0"으로 따로 본다
        self.digit_ids = [self.tok.encode(str(d), add_special_tokens=False)[0] for d in range(10)]

    def _prompt(self, rec):
        msgs = [{"role": "system", "content": BC_SYSTEM},
                {"role": "user", "content": BC_USER.format(nl=rec["informal"], lean=rec["formal"], passed=True)}]
        try:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=True)
        except TypeError:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)

    @torch.no_grad()
    def _last_logprobs(self, prompts, extra):
        enc = self.tok(prompts, return_tensors="pt", padding=True, truncation=True,
                       max_length=self.max_len + extra).to(self.model.device)
        return torch.log_softmax(self.model(**enc).logits[:, -1, :].float(), dim=-1)

    @torch.no_grad()
    def judge(self, recs, batch_size, think_tokens, sink):
        for i in range(0, len(recs), batch_size):
            chunk = recs[i:i + batch_size]
            base = [self._prompt(r) for r in chunk]
            gen = self._reason(base, think_tokens)
            heads, closed = [], []
            for p, g in zip(base, gen):
                # 생성 결과를 디코딩하면 <think> 태그가 빠질 수 있어서 </think> 위치로 자른다
                end = g.find("</think>")
                thought = g[:end] if end >= 0 else g
                closed.append(end >= 0)
                heads.append(p + thought.rstrip() + "\n</think>\n\n")
            extra = think_tokens + 32

            # BPE는 공백을 다음 단어에 붙인다(" true"). 프롬프트를 공백으로 끝내면 모델이 낯선 위치에서 답하게 된다
            lp = self._last_logprobs([h + '{\n  "faithful":' for h in heads], extra)
            t = torch.logsumexp(lp[:, self.true_ids], -1)
            f = torch.logsumexp(lp[:, self.false_ids], -1)
            p_false = torch.sigmoid(f - t)
            tf_mass = (t.exp() + f.exp()).cpu().tolist()

            # faithful은 더 확률 높은 쪽으로 채우고 grade 첫 자리 확률을 본다
            gh = [h + '{\n  "faithful": ' + ("false" if pf > 0.5 else "true") + ',\n  "grade": '
                  for h, pf in zip(heads, p_false.tolist())]
            lp = self._last_logprobs(gh, extra)
            d = lp[:, self.digit_ids].exp()
            d_mass = d.sum(-1)
            d = d / d_mass.unsqueeze(-1)
            lp1 = self._last_logprobs([g + "1" for g in gh], extra)
            p10_given_1 = lp1[:, self.digit_ids[0]].exp() / lp1.exp().sum(-1)  # "1" 다음에 "0"이 올 확률
            grade = (d * torch.arange(10, device=d.device)).sum(-1) + d[:, 1] * p10_given_1 * 9  # 1 -> 10 로 옮긴 몫

            batch = []
            for r, g, pf, m, dm, eg, c in zip(chunk, gen, p_false.tolist(), tf_mass, d_mass.tolist(),
                                             grade.tolist(), closed):
                batch.append({"id": r["id"], "p_err": 1 - eg / 10, "p_err_faithful": pf, "exp_grade": eg,
                              "yesno_mass": m, "digit_mass": dm, "think_closed": c, "reason": g})
            sink(batch)
            print(f"\r판정 {i + len(chunk)}/{len(recs)}", end="", flush=True)
        print()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--load-4bit", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--think-tokens", type=int, default=768)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    recs = read_jsonl(a.data)
    if a.limit:
        recs = recs[:a.limit]
    save = Appender(a.out, {"judge": f"bcjudge[{a.model}:think{a.think_tokens}]"})
    todo = [r for r in recs if r["id"] not in save.done]
    print(f"이미 된 것 {len(recs) - len(todo)}개, 남은 것 {len(todo)}개")
    BCJudge(a.model, load_4bit=a.load_4bit).judge(todo, a.batch_size, a.think_tokens, save)

    lab = {r["id"]: r["error"] for r in recs}
    rows = [x for x in read_jsonl(a.out) if x["id"] in lab]
    print(f"저장: {a.out}  (true/false 확률 합 0.5 미만 {sum(x['yesno_mass'] < 0.5 for x in rows)}개, "
          f"thinking이 잘린 것 {sum(not x['think_closed'] for x in rows)}개)")
    y = [lab[x["id"]] for x in rows]
    if len(set(y)) == 2:
        from sklearn.metrics import roc_auc_score
        for k in ["p_err", "p_err_faithful"]:
            v = [x[k] for x in rows]
            ok = np.mean([s for s, t in zip(v, y) if t == 0])
            bad = np.mean([s for s, t in zip(v, y) if t == 1])
            print(f"{k}: 정상 평균 {ok:.3f} / 오류 평균 {bad:.3f}, AUC {roc_auc_score(y, v):.3f}")


if __name__ == "__main__":
    main()
