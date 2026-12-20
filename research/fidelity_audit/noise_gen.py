"""노이즈 크기를 지정해서 합성 오류를 만든다 (GPU).

FormalRx의 오류 주입 프롬프트(논문 부록 I, "Negative Example Synthesis through the SCI")를 그대로 쓰되,
그 프롬프트의 Minimality 규칙("Change only what the gap requires. Keep parameter order, naming, code style...")
자리에 노이즈 단계별 규칙을 넣는다. FormalRx 합성 오류가 최소 편집에 몰린 이유가 이 규칙이라고 보고,
이것만 바꿔서 노이즈 크기를 조절한다.

  L1_err  최소 편집 (FormalRx 원래 규칙)
  L2_err  오류가 들어간 가정이나 결론 하나를 다른 사람이 쓴 것처럼 다시 쓴다
  L3_err  두 단계로 만든다. 먼저 씨앗 명제를 보여 주지 않고 informal 문장만으로 새로 형식화하고(L3_auto),
          거기에 최소 편집으로 오류를 넣는다. 처음엔 "처음부터 다시 쓰면서 오류를 넣어라"라고 한 번에 시켰는데,
          시험 실행에서 모델이 씨앗을 거의 그대로 베껴서 바꿨다. 씨앗을 안 보여 주면 베낄 수가 없다.
          실제 모델 생성 오류(ProofNetVerif)도 이렇게 독립적인 형식화에서 나온다.
          L3_auto 자체에도 오류가 있을 수 있어서 L3_auto는 라벨 없는 중간 산물로만 저장한다.
  S_ok    씨앗 명제에 뜻이 바뀌지 않는 겉모양 변환만 한다 (변수·가정 이름 바꾸기). 오류 없음
  S_err   L1_err에 같은 겉모양 변환을 한다. 뜻의 오류는 L1_err와 같고 겉모양 거리만 커진다

S_ok/S_err는 규칙으로 만들어 뜻이 그대로임이 보장된다. 처음엔 LLM에게 '뜻은 그대로 다시 쓰기'(L3_ok)를
시켰는데, 시험 실행에서 ¬를 붙이는 등 뜻을 바꿔 버려서 규칙 변환으로 바꿨다.
이 둘이 있어야 "겉모양이 다르면 틀린 명제"라는 지름길을 probe가 배우지 못하고,
겉모양 노이즈와 뜻의 노이즈를 따로 움직여 볼 수 있다.

LLM이 만든 단계는 씨앗과의 토큰 거리(noise_probe.py의 d_rel)로 확인한다. 씨앗과 같으면(오류를 안 넣음)
버리고 다시 만든다. L3_err는 거리가 --l3-min 이상이어야 받는다. 최대 --tries번.
씨앗은 FormalRx-Test의 맞는(Aligned) 명제다. FormalRx처럼 MiniF2F와 ProofNet은 씨앗에서 빠져 있다.

한계: FormalRx는 생성한 명제를 Lean으로 컴파일해서 실패한 것을 버렸다. 우리 Lean 환경(v4.8)은
FormalRx 씨앗 버전(v4.24)과 달라서 아직 이 단계를 못 한다. 새 Lean 환경을 만든 뒤 걸러야 한다.

사용:
  python noise_gen.py --syn data/frx_test.jsonl --n-seeds 500 --model Qwen/Qwen3-14B --load-4bit \
      --out data/noise_gen.jsonl
"""
import argparse
import json
import random
import re
from pathlib import Path

import numpy as np
import torch
from rapidfuzz.distance import Levenshtein
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

from data import read_jsonl
from noise_probe import tokens


def d_rel(a, b):
    ta, tb = tokens(a), tokens(b)
    return Levenshtein.distance(ta, tb) / max(len(ta), len(tb), 1)

HEAD = """Role. You are a formal verification expert specializing in Lean 4 theorem statements. Given a correct Lean statement paired with its informal version, generate a negative example by injecting a specific misalignment drawn from the SCI taxonomy.

Goal. Produce a statement that compiles in Lean 4 but is semantically misaligned with the informal statement. The error must be realistic, the kind a human formalizer could plausibly write.

Gap taxonomy. S (Semantic-Critical): changes to mathematical objects, structures, or concepts. I (Implementation): formalization-specific computation or syntax issues. C (Constraint): conditions, ranges, premises, conclusions. Pick the gap directly inferable from the difference between the informal statement and the formal code.

Modification rules.
- Theorem name: identical to the original, no suffix.
- Compilation: the modified statement must compile in Lean 4 with the same imports and header.
"""

CHANGE = "\nBefore the Lean block, add one line \"CHANGE: <what you changed, in a few words>\". The statement must not be identical to the given one.\n"

STYLE = {
    "L1_err": "- Minimality: change only what the gap requires. Keep parameter order, naming, code style, and unrelated constraints identical.",
    "L2_err": "- Local rewrite: besides injecting the gap, rewrite the hypothesis or conclusion that contains the error the way a different formalizer would write it (different variable names, different but natural Mathlib idioms). Keep the rest of the statement identical.",
}

TAIL = """- Real difference: the modified statement must differ from the original at the semantic level.
- Avoid trivializing the problem. Do not flip the math domain, remove every hypothesis, or otherwise disconnect from the informal statement.

Input.
informal_statement: {informal}
formal_statement (target to modify):
{formal}

Output. First a line "GAP: <short gap name>", then a line "CHANGE: <what you changed, in a few words>", then the complete modified Lean statement in one ```lean block. No other text. The statement must not be identical to the given one."""

AUTO_PROMPT = """You are a Lean 4 and Mathlib expert. Formalize the following informal statement as a single Lean 4 theorem statement ending with ":= by sorry". Use the theorem name {name}. Use Lean 4 and current Mathlib syntax (for example `fun x => ...`, not Lean 3 `λ x, ...`), and declare every variable and function you use as an explicit binder. Output only one ```lean block.

informal_statement: {informal}"""

# Kimina-Autoformalizer-7B (AI-MO, Apache-2.0) 모델 카드 Quick Start의 형식
KIMINA_SYSTEM = "You are an expert in mathematics and Lean 4."
KIMINA_PROMPT = "Please autoformalize the following problem in Lean 4 with a header. Use the following theorem names: {name}.\n\n{informal}"

OK_PROMPT = """You are a formal verification expert specializing in Lean 4 theorem statements. Given a correct Lean statement paired with its informal version, write an independent formalization of the same informal statement from scratch, as a different formalizer would: use your own variable names, binder structure, and Mathlib idioms, so that it does not look like an edit of the given code. It must be fully faithful to the informal statement and compile in Lean 4 with the same imports. Keep the theorem name identical.

informal_statement: {informal}
formal_statement (for reference):
{formal}

Output. First a line "GAP: none", then the complete Lean statement in one ```lean block. No other text."""

LEAN = re.compile(r"```(?:lean4?|)\s*\n(.*?)```", re.S)
GAP = re.compile(r"GAP:\s*(.+)")


def theorem_name(formal):
    m = re.match(r"\s*(?:theorem|lemma)\s+(\S+)", formal or "")
    return m.group(1) if m else "X"


def strip_header(formal):
    # Kimina는 import, open 같은 header까지 낸다. 거리와 비교는 정리 부분만으로 한다
    if not formal:
        return formal
    m = list(re.finditer(r"^\s*(theorem|lemma)\b", formal, re.M))
    return formal[m[-1].start():].strip() if m else formal


def prompt(level, rec, kimina=False):
    if level == "L3_auto":
        if kimina:
            return KIMINA_PROMPT.format(name=theorem_name(rec["formal"]), informal=rec["informal"])
        return AUTO_PROMPT.format(name=theorem_name(rec["formal"]), informal=rec["informal"])
    if level == "L3_err":
        # 1단계에서 씨앗을 보지 않고 새로 형식화한 명제(rec["auto"])에 최소 편집으로 오류를 넣는다
        return HEAD + STYLE["L1_err"] + "\n" + TAIL.format(informal=rec["informal"], formal=rec["auto"])
    if level == "L3_ok":
        return OK_PROMPT.format(informal=rec["informal"], formal=rec["formal"])
    return HEAD + STYLE[level] + "\n" + TAIL.format(informal=rec["informal"], formal=rec["formal"])


BINDER = re.compile(r"[({\[]\s*([A-Za-z_][\w'₀-₉]*(?:\s+[A-Za-z_][\w'₀-₉]*)*)\s*:")
BOUND = re.compile(r"[∀∃λ]\s*([A-Za-z_][\w'₀-₉]*(?:\s+[A-Za-z_][\w'₀-₉]*)*)\s*[,:]")
IDENT = re.compile(r"(?<![\w'.])([A-Za-z_][\w'₀-₉]*)(?![\w'₀-₉])")


def surface(formal, rng):
    """뜻이 바뀌지 않는 이름 바꾸기. 괄호 binder와 ∀/∃/λ로 묶인 이름만 바꾼다.
    정리 이름, Mathlib 이름, 점이 붙은 이름(A.x)은 건드리지 않는다."""
    if not formal:
        return None
    head, _, body = formal.partition(" ")
    m = re.match(r"\s*(theorem|lemma)\s+\S+", formal)
    keep_until = m.end() if m else 0
    names = []
    for pat in (BINDER, BOUND):
        for g in pat.finditer(formal, keep_until):
            names += [n for n in g.group(1).split() if n not in names and n != "_"]
    if not names:
        return None
    fresh = {}
    for k, n in enumerate(names):
        stem = "h" if n.startswith("h") else rng.choice(["a", "b", "u", "v", "w", "t", "k", "m"])
        fresh[n] = f"{stem}{k}_"
    tail = IDENT.sub(lambda g: fresh.get(g.group(1), g.group(1)), formal[keep_until:])
    return formal[:keep_until] + tail


class Generator:
    def __init__(self, model, load_4bit, max_new, think=False):
        self.think = think
        self.kimina = "kimina" in model.lower()
        q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16) if load_4bit else None
        self.tok = AutoTokenizer.from_pretrained(model)
        self.tok.padding_side = "left"
        self.model = AutoModelForCausalLM.from_pretrained(model, quantization_config=q, torch_dtype=torch.bfloat16,
                                                          device_map="auto")
        self.max_new = max_new

    def chat(self, text):
        msgs = [{"role": "user", "content": text}]
        if self.kimina:
            msgs = [{"role": "system", "content": KIMINA_SYSTEM}] + msgs
        try:
            # Qwen3 생각 단계는 기본으로 끈다. 켜면(--think) 느리지만 지시를 더 잘 따른다
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=self.think)
        except TypeError:
            return self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)

    @torch.no_grad()
    def __call__(self, texts):
        enc = self.tok([self.chat(t) for t in texts], return_tensors="pt", padding=True).to(self.model.device)
        # Kimina 모델 카드는 temperature 0.6, top_p 0.95
        out = self.model.generate(**enc, max_new_tokens=self.max_new, do_sample=True,
                                  temperature=0.6 if self.kimina else 0.7, top_p=0.95,
                                  pad_token_id=self.tok.pad_token_id or self.tok.eos_token_id)
        return [self.tok.decode(o[enc["input_ids"].shape[1]:], skip_special_tokens=True) for o in out]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--syn", default="data/frx_test.jsonl")
    ap.add_argument("--n-seeds", type=int, default=500)
    ap.add_argument("--levels", nargs="+", default=["L1_err", "L2_err", "L3_err"], help="L3_err를 넣으면 L3_auto가 먼저 만들어진다")
    ap.add_argument("--tries", type=int, default=3)
    ap.add_argument("--think", action="store_true", help="Qwen3 생각 단계를 켠다. --max-new를 2048 이상으로")
    ap.add_argument("--l3-min", type=float, default=0.25, help="L3_err로 받을 최소 거리")
    ap.add_argument("--model", default="Qwen/Qwen3-14B")
    ap.add_argument("--auto-model", default=None,
                    help="L3_auto(씨앗 없이 새로 형식화)에 쓸 모델. 비우면 --model. Lean 4 autoformalizer를 권장")
    ap.add_argument("--load-4bit", action="store_true")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--max-new", type=int, default=512)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="data/noise_gen.jsonl")
    a = ap.parse_args()

    seeds = [r for r in read_jsonl(a.syn) if not r["error"]]
    random.Random(a.seed).shuffle(seeds)
    seeds = seeds[:a.n_seeds]
    rng = random.Random(a.seed)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    def load_done():
        rows = {}
        if out.exists():
            for line in out.read_text(encoding="utf-8").splitlines():
                try:
                    x = json.loads(line)
                    rows[x["id"]] = x
                except json.JSONDecodeError:
                    pass
        return rows

    # 1단계: L1_err, L2_err, 그리고 L3_err를 위한 씨앗 없는 새 형식화(L3_auto)
    first = [lv for lv in a.levels if lv != "L3_err"] + (["L3_auto"] if "L3_err" in a.levels else [])
    done = load_done()
    jobs = [(lv, r) for r in seeds for lv in first if f"{r['id']}::{lv}" not in done]
    print(f"씨앗 {len(seeds)}개, 1단계 남은 것 {len(jobs)}개")
    gen = None

    def accept(lv, seed, formal):
        if not formal:
            return False
        if lv == "L3_auto":
            return d_rel(formal, seed["formal"]) > 0
        if lv == "L3_err":
            return d_rel(formal, seed["auto"]) > 0 and d_rel(formal, seed["formal"]) >= a.l3_min
        return d_rel(formal, seed["formal"]) > 0


    def run(jobs):
        with open(out, "a", encoding="utf-8") as f:
            for i in range(0, len(jobs), a.batch):
                chunk = jobs[i:i + a.batch]
                best = [None] * len(chunk)
                todo = list(range(len(chunk)))
                for t in range(a.tries):
                    if not todo:
                        break
                    outs = gen([prompt(chunk[k][0], chunk[k][1], gen.kimina) for k in todo])
                    left = []
                    for k, txt in zip(todo, outs):
                        lv, r = chunk[k]
                        # 생각 단계 안에도 lean 블록이 나올 수 있어서 마지막 것을 답으로 본다
                        ans = txt.split("</think>")[-1]
                        ms, gs = LEAN.findall(ans), GAP.findall(ans)
                        if ms:
                            formal = strip_header(ms[-1].strip())
                        elif re.search(r"^\s*(theorem|lemma)\b", ans, re.M):
                            # Kimina는 코드 블록 없이 Lean 코드만 낸다
                            formal = strip_header(ans.strip())
                        else:
                            formal = None
                        rec = {"formal": formal, "gap": gs[-1].strip() if gs else None, "raw": txt, "tries": t + 1}
                        if accept(lv, r, formal):
                            best[k] = rec
                        else:
                            best[k] = {**(best[k] or rec), "tries": t + 1}
                            left.append(k)
                    todo = left
                for k, (lv, r) in enumerate(chunk):
                    rec = best[k]
                    ok = accept(lv, r, rec["formal"])
                    row = {"id": f"{r['id']}::{lv}", "seed_id": r["id"], "level": lv, "error": None if lv == "L3_auto" else 1, "informal": r["informal"],
                           "formal": rec["formal"] if ok else None, "gap": rec["gap"], "tries": rec["tries"], "accepted": ok,
                           "d_rel_seed": d_rel(rec["formal"], r["formal"]) if rec["formal"] else None, "raw": rec["raw"]}
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    # 규칙 변환 단계: 씨앗(S_ok)과 L1_err(S_err)에 같은 이름 바꾸기
                    if lv == "L1_err":
                        for name, src, err in (("S_ok", r["formal"], 0), ("S_err", row["formal"], 1)):
                            tf = surface(src, rng) if src else None
                            f.write(json.dumps({"id": f"{r['id']}::{name}", "seed_id": r["id"], "level": name, "error": err,
                                                "informal": r["informal"], "formal": tf, "gap": row["gap"] if err else "none",
                                                "accepted": tf is not None,
                                                "d_rel_seed": d_rel(tf, r["formal"]) if tf else None}, ensure_ascii=False) + "\n")
                f.flush()
                print(f"\r{min(i + a.batch, len(jobs))}/{len(jobs)}", end="", flush=True)

    def load(name):
        nonlocal gen
        if gen is not None:
            # 16GB에 모델 두 개를 같이 못 올려서 바꿀 때마다 내린다
            del gen.model
            torch.cuda.empty_cache()
        gen = Generator(name, a.load_4bit, a.max_new, a.think)
        gen.name = name

    auto_model = a.auto_model or a.model
    main_jobs = [j for j in jobs if j[0] != "L3_auto"]
    auto_jobs = [j for j in jobs if j[0] == "L3_auto"]
    if main_jobs:
        load(a.model)
        run(main_jobs)
    if auto_jobs:
        if gen is None or gen.name != auto_model:
            load(auto_model)
        run(auto_jobs)

    # 2단계: 받아들여진 L3_auto에 최소 편집으로 오류를 넣는다
    if "L3_err" in a.levels:
        done = load_done()
        jobs = []
        for r in seeds:
            au = done.get(f"{r['id']}::L3_auto")
            if au and au.get("accepted") and f"{r['id']}::L3_err" not in done:
                jobs.append(("L3_err", {**r, "auto": au["formal"]}))
        print(f"\n2단계(L3_err) 남은 것 {len(jobs)}개")
        if jobs:
            if gen is None or gen.name != a.model:
                load(a.model)
            run(jobs)
    print("\n저장:", out)


if __name__ == "__main__":
    main()
