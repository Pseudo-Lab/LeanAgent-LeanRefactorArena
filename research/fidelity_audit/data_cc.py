"""두 번째 실제 데이터와 합성 데이터 표본을 pnv.jsonl과 같은 형식으로 만든다.

cc    : ConsistencyCheck (ReForm, Chen et al. 2025, MIT). miniF2F/ProofNet 공식 formalization에
        전문가 2명이 라벨, 불일치는 senior 1명이 정리. error = 1 - human_check.
        ProofNet 문제는 ProofNetVerif와 같은 문제일 수 있어서 overlap_pnv를 붙이고,
        겹치는 문제를 뺀 파일(_noov)도 같이 만든다.
frx   : FormalRx-Test 7030개 중 오류 유형 비율을 유지한 표본. 역번역·BC judge는 생성이 길어서
        전부 돌리기 어렵다. FormalRx 점수는 이미 7030개 전부 있으니 id만 맞추면 된다.

사용:
  python data_cc.py cc --pnv data/pnv.jsonl --out data/cc.jsonl
  python data_cc.py frx --syn data/frx_test.jsonl --n 1000 --out data/frx_s1000.jsonl
"""
import argparse
import json
import random
import re
from collections import defaultdict
from pathlib import Path

from data import read_jsonl


def norm(s):
    # 같은 문제인지 볼 때만 쓴다. TeX 기호와 공백 차이는 무시
    return re.sub(r"[\s$\\{}]", "", (s or "").lower())


def pnv_keys(pnv_path):
    names, texts = set(), set()
    for r in read_jsonl(pnv_path):
        mid = r["id"].split("-", 1)[1].rsplit("-", 1)[0]   # valid-Rudin|exercise_4_5a-1 -> Rudin|exercise_4_5a
        names.add(mid)
        names.add(mid.split("|")[-1])
        texts.add(norm(r["informal"]))
    return names, texts


def as_bool(v):
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes")
    return bool(v)


def write(rows, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def prep_cc(pnv_path, out):
    from datasets import load_dataset
    ds = load_dataset("GuoxinChen/ConsistencyCheck")
    raw = [r for sp in ds for r in ds[sp]]
    names, texts = pnv_keys(pnv_path) if pnv_path else (set(), set())

    rows = []
    for i, r in enumerate(raw):
        src = (r.get("data_source") or "unknown").lower()
        name = str(r.get("name", i))
        # ProofNet 이름은 "Rudin|exercise_1_1a" 꼴일 수도, 책 없이 "exercise_1_1a"일 수도 있다
        book = name.split("|")[0] if "|" in name else src
        ov = int(src != "minif2f" and (name in names or name.split("|")[-1] in names
                                       or norm(r["informal_statement"]) in texts))
        rows.append({"id": f"cc-{src}-{name}-{i}", "informal": r["informal_statement"],
                     "formal": r["formal_statement"], "error": int(not as_bool(r["human_check"])),
                     "source": src, "book": book, "split": r.get("split", ""),
                     "overlap_pnv": ov, "human_reason": r.get("human_reason") or ""})
    write(rows, out)
    noov = [r for r in rows if not r["overlap_pnv"]]
    out_noov = str(Path(out).with_name(Path(out).stem + "_noov.jsonl"))
    write(noov, out_noov)

    by = defaultdict(list)
    for r in rows:
        by[r["source"]].append(r["error"])
    print(f"저장: {out} ({len(rows)}개), {out_noov} ({len(noov)}개)")
    for s, e in sorted(by.items()):
        print(f"  {s:10s} n={len(e):4d}  오류율={sum(e) / len(e):.3f}")
    print(f"  ProofNetVerif와 겹치는 문제 {len(rows) - len(noov)}개")


def prep_frx(syn_path, n, out, seed):
    recs = read_jsonl(syn_path)
    by = defaultdict(list)
    for r in recs:
        by[r.get("error_type") or "N/A"].append(r)
    rng = random.Random(seed)
    frac = n / len(recs)
    pick = []
    for t, rs in sorted(by.items()):
        # 비율대로 뽑되 아주 드문 유형도 하나는 남긴다
        k = max(1, round(len(rs) * frac))
        pick += rng.sample(rs, min(k, len(rs)))
    rng.shuffle(pick)
    write(pick, out)
    print(f"저장: {out} ({len(pick)}개, 유형 {len(by)}개, 오류율 {sum(r['error'] for r in pick) / len(pick):.3f})")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cc")
    c.add_argument("--pnv", default="data/pnv.jsonl")
    c.add_argument("--out", default="data/cc.jsonl")
    f = sub.add_parser("frx")
    f.add_argument("--syn", default="data/frx_test.jsonl")
    f.add_argument("--n", type=int, default=1000)
    f.add_argument("--seed", type=int, default=0)
    f.add_argument("--out", default="data/frx_s1000.jsonl")
    a = ap.parse_args()
    if a.cmd == "cc":
        prep_cc(a.pnv, a.out)
    else:
        prep_frx(a.syn, a.n, a.out, a.seed)


if __name__ == "__main__":
    main()
