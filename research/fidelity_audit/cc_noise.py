"""ConsistencyCheck 오류의 노이즈 크기를 ProofNetVerif의 맞는 후보를 기준으로 잰다. GPU 필요 없음.

ConsistencyCheck는 문제당 명제가 하나라 자기 안에서는 거리를 잴 수 없다. 대신 ProofNet 문제 371개 중
361개는 ProofNetVerif에 같은 문제(informal 문장 기준)가 있고, 거기에는 맞는 후보가 섞여 있다.
그 맞는 후보들과의 최소 토큰 편집 거리(noise_probe.py와 같은 d_rel)를 잰다.
  cc_err : ConsistencyCheck 오류 명제의 거리   (재려는 값)
  cc_ok  : ConsistencyCheck 맞는 명제의 거리   (같은 문제를 다른 사람이 쓴 표현 차이, 기준선)
  pnv_err: ProofNetVerif 오류의 거리           (비교 대상)

배경: 사전 예측 P1이 틀렸고, ConsistencyCheck의 judge 순위가 ProofNetVerif보다 합성 데이터와 더 비슷했다.
"노이즈 크기가 비슷한 데이터끼리 순위가 비슷하다"는 설명을 결과를 본 뒤에 세웠으므로 이 실험은 사후 검증이다.

실행 전 예측 (2026-12-20)
  1. cc_err 중앙값 < pnv_err 중앙값
  2. cc_err - cc_ok 중앙값 차이가 pnv_err - (ProofNetVerif 맞는 명제끼리 기준선) 차이보다 작다
     (ConsistencyCheck 오류는 맞는 명제와 겉모습이 거의 같은 작은 노이즈)

사용:
  python cc_noise.py --cc data/cc.jsonl --pnv data/pnv.jsonl --scores scores_cc \
      --judges direct14b=q14b_strict.jsonl frx8b=frx8b.jsonl --out results/cc_noise
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from rapidfuzz.distance import Levenshtein
from scipy.stats import mannwhitneyu
from sklearn.metrics import roc_auc_score

from data import read_jsonl
from data_cc import norm
from noise_probe import tokens


def nearest(tok, refs):
    if not refs:
        return np.nan
    return min(Levenshtein.distance(tok, r) / max(len(tok), len(r), 1) for r in refs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cc", default="data/cc.jsonl")
    ap.add_argument("--pnv", default="data/pnv.jsonl")
    ap.add_argument("--scores", default="scores_cc")
    ap.add_argument("--judges", nargs="*", default=[])
    ap.add_argument("--out", default="results/cc_noise")
    a = ap.parse_args()

    pnv = read_jsonl(a.pnv)
    ok_ref = defaultdict(list)
    for r in pnv:
        if not r["error"]:
            ok_ref[norm(r["informal"])].append(tokens(r["formal"]))

    # ProofNetVerif 안에서의 값도 같은 함수로 다시 잰다 (noise_probe.py와 같은 정의)
    rows = []
    for r in pnv:
        refs = ok_ref[norm(r["informal"])]
        t = tokens(r["formal"])
        if r["error"]:
            d = nearest(t, refs)
        else:
            d = nearest(t, [x for x in refs if x != t] or [])
        rows.append({"set": "pnv", "id": r["id"], "error": int(r["error"]), "d_rel": d})

    cc = [r for r in read_jsonl(a.cc) if r.get("source") != "minif2f"]
    matched = 0
    for r in cc:
        refs = ok_ref.get(norm(r["informal"]), [])
        matched += bool(refs)
        rows.append({"set": "cc", "id": r["id"], "error": int(r["error"]), "d_rel": nearest(tokens(r["formal"]), refs)})
    df = pd.DataFrame(rows)
    print(f"ConsistencyCheck ProofNet {len(cc)}개 중 ProofNetVerif 맞는 후보와 짝지은 것 {matched}개")

    def med(s, e):
        return df[(df.set == s) & (df.error == e)]["d_rel"].dropna()

    tab = []
    for s in ["cc", "pnv"]:
        for e in [1, 0]:
            m = med(s, e)
            tab.append({"set": s, "error": e, "n": len(m), "q25": m.quantile(.25), "median": m.median(), "q75": m.quantile(.75)})
    tab = pd.DataFrame(tab)
    print("\n노이즈 크기 (ProofNetVerif 맞는 후보와의 최소 거리)")
    print(tab.round(3).to_string(index=False))

    ce, co, pe, po = med("cc", 1), med("cc", 0), med("pnv", 1), med("pnv", 0)
    p1 = mannwhitneyu(ce, pe).pvalue
    print(f"\n예측 1  cc_err {ce.median():.3f} vs pnv_err {pe.median():.3f}  (Mann-Whitney p = {p1:.3g})")
    print(f"예측 2  cc_err - cc_ok = {ce.median() - co.median():.3f},  pnv_err - pnv_ok = {pe.median() - po.median():.3f}")
    print(f"        cc_err vs cc_ok Mann-Whitney p = {mannwhitneyu(ce, co).pvalue:.3g}")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "cc_noise.csv", index=False)
    tab.to_csv(out / "cc_noise_summary.csv", index=False)

    # 짝지은 ConsistencyCheck 문장 안에서, 노이즈 크기 중앙값 아래/위 오류 각각 vs 맞는 명제 전체 AUC
    judges = dict(x.split("=", 1) for x in a.judges)
    sub = df[(df.set == "cc") & df.d_rel.notna()].set_index("id")
    if judges and len(sub):
        e = sub[sub.error == 1]
        cut = e["d_rel"].median()
        res = []
        for j, fn in judges.items():
            p = Path(a.scores) / fn
            if not p.exists():
                continue
            sc = {x["id"]: x["p_err"] for x in read_jsonl(p)}
            ok = [sc[i] for i in sub.index[sub.error == 0] if i in sc]
            row = {"judge": j}
            for name, ids in [("small", e.index[e.d_rel <= cut]), ("large", e.index[e.d_rel > cut])]:
                er = [sc[i] for i in ids if i in sc]
                row[f"auc_{name}"] = roc_auc_score(np.r_[np.ones(len(er)), np.zeros(len(ok))], er + ok) if er and ok else np.nan
                row[f"n_{name}"] = len(er)
            res.append(row)
        rt = pd.DataFrame(res)
        rt.to_csv(out / "cc_noise_auc.csv", index=False)
        print(f"\nConsistencyCheck ProofNet 문장, 노이즈 크기 중앙값 {cut:.3f} 기준 judge AUC")
        print(rt.round(3).to_string(index=False))
    print("\n저장:", out)


if __name__ == "__main__":
    main()
