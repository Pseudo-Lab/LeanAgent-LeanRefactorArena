"""conformal selection(사람 검토 없이 '맞음'으로 통과시킬 명제 고르기)이 드문 그룹(꼬리)에서도 FDR을 지키는지 본다.
GPU 필요 없음.

conformal selection은 Jin & Candes의 공식 패키지 ConfSelect (github.com/ying531/conformal-selection,
confselect-python, MIT)를 쓴다.
  - 점수는 논문의 clipped score:  V = M * 1{Y > c} + c * 1{Y <= c} - mu(X)
    여기서 Y = 1(맞음), c = 0.5, mu(X) = judge가 본 '맞을 확률'. test 쪽은 V_hat = c - mu(X)
  - p-value는 ConfSelect.conformal_select로 계산하고, 선택은 같은 패키지의 BH()로 한다.
    conformal_select 안의 BH 단계는 마지막 한 개를 빼고 고르는데(range(max) 에 +1이 없음),
    같은 파일의 BH()는 +1이 있어 BH 정의와 맞는다. 그래서 p-value만 가져다 BH()에 넣는다.

real  실제 ProofNetVerif. 그룹 = 수학 분야(문제 출처 교과서). 작은 교과서(118~193개)가 꼬리.
      명제를 문제 단위로 반씩 나눠 한쪽은 사람 라벨이 있는 calibration, 다른 쪽은 test로 쓰고
        marginal : 전체 calibration 하나로 고르기 (보장은 전체 평균 FDR)
        mondrian : 그룹마다 그 그룹 calibration으로 따로 고르기 (그룹마다 FDR 보장)
      를 반복 비교한다.
      ProofNetVerif는 문제 하나에 Lean 후보가 평균 10개라 같은 문제의 후보끼리 라벨이 비슷하다. conformal 보장은
      명제들이 exchangeable하다고 가정하니, --one-per-problem 을 주면 반복마다 문제당 후보 하나만 뽑아서
      이 가정을 맞춘 경우와 비교할 수 있다.
synth 합성 FormalRx-Test. 오류 유형마다 '통과되어 버리는 비율'(leak rate)이 유형 빈도와 어떤 관계인지 본다.
      오류 유형은 test 때 모르니 유형별 보정은 못 하고, marginal 선택에서 어떤 유형이 새는지만 본다.

사용:
  pip install -e "git+https://github.com/ying531/conformal-selection#egg=conformal-selection&subdirectory=confselect-python"
  python tail_conformal.py real --data data/pnv.jsonl \
      --scores scores/q14b_strict.jsonl scores/q14b_backtrans.jsonl scores/frx8b.jsonl --out results/tail
  python tail_conformal.py synth --syn-hidden hidden/frxtest_q14b --syn data/frx_test.jsonl --out results/tail
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from ConfSelect.confselect import BH, conformal_select
from scipy.stats import rankdata, spearmanr

from data import read_jsonl
from synth_probe import load_hidden
from tail_diversity import pca_space, probe

C, M = 0.5, 1e6


def select(mu_cal, ycorrect_cal, mu_test, q):
    """mu = 맞을 확률. 반환: test 안에서 고른 위치."""
    cal = M * (ycorrect_cal > C) + C * (ycorrect_cal <= C) - mu_cal
    test = C - mu_test
    _, p = conformal_select(cal, test, q=q)
    sel = BH(p, q=q)
    return np.asarray(sel, int)


def fdp(sel, ycorrect):
    return 0.0 if len(sel) == 0 else float(np.mean(ycorrect[sel] == 0))


def book_of(i):
    return i.split("|")[0].split("-", 1)[1]


def cmd_real(a):
    rng = np.random.default_rng(a.seed)
    np.random.seed(a.seed)  # ConfSelect의 tie-break가 np.random을 쓴다
    recs = read_jsonl(a.data)
    ids = [r["id"] for r in recs]
    ycor = np.array([1 - r["error"] for r in recs])
    book = np.array([book_of(i) for i in ids])
    problem = np.array([r["informal"] for r in recs])
    p_err = np.mean([rankdata(np.array([d[i] for i in ids])) / len(ids)
                     for d in ({r["id"]: r["p_err"] for r in read_jsonl(p)} for p in a.scores)], 0)
    mu = 1 - p_err
    probs = np.unique(problem)
    books = sorted(set(book))

    rows = []
    for rep in range(a.reps):
        cal_p = set(rng.choice(probs, len(probs) // 2, replace=False))
        is_cal = np.array([p in cal_p for p in problem])
        keep = np.ones(len(ids), bool)
        if a.one_per_problem:
            keep[:] = False
            for p in probs:
                keep[rng.choice(np.flatnonzero(problem == p))] = True
        cal, test = np.flatnonzero(is_cal & keep), np.flatnonzero(~is_cal & keep)
        # marginal
        s = test[select(mu[cal], ycor[cal], mu[test], a.q)]
        res = {"marginal": s}
        # mondrian: 그룹마다 따로
        picks = []
        for b in books:
            cb, tb = cal[book[cal] == b], test[book[test] == b]
            if len(cb) == 0 or len(tb) == 0:
                continue
            picks.append(tb[select(mu[cb], ycor[cb], mu[tb], a.q)])
        res["mondrian"] = np.concatenate(picks) if picks else np.array([], int)
        for method, sel in res.items():
            rows.append({"rep": rep, "method": method, "book": "ALL", "fdp": fdp(sel, ycor),
                         "n_sel": len(sel), "power": len(sel) and np.sum(ycor[sel]) / max(1, ycor[test].sum())})
            for b in books:
                sb = sel[book[sel] == b]
                tb = test[book[test] == b]
                rows.append({"rep": rep, "method": method, "book": b, "fdp": fdp(sb, ycor),
                             "n_sel": len(sb), "power": np.sum(ycor[sb]) / max(1, ycor[tb].sum())})
    df = pd.DataFrame(rows)
    size = pd.Series(book).value_counts()
    summ = df.groupby(["book", "method"]).agg(fdr=("fdp", "mean"), power=("power", "mean"),
                                              n_sel=("n_sel", "mean")).unstack("method")
    summ.columns = [f"{x}_{y}" for x, y in summ.columns]
    summ["size"] = [size.get(b, len(book)) for b in summ.index]
    summ["problems"] = [len(set(problem[book == b])) if b != "ALL" else len(probs) for b in summ.index]
    summ["correct_rate"] = [ycor[book == b].mean() if b != "ALL" else ycor.mean() for b in summ.index]
    summ = summ.sort_values("size")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    summ.to_csv(out / ("conformal_real_by_book_1pp.csv" if a.one_per_problem else "conformal_real_by_book.csv"))
    print(f"q = {a.q}, 반복 {a.reps}번 (FDR = 반복 평균 FDP)")
    print(summ.round(3).to_string())
    over = summ.drop("ALL")
    print(f"\nFDR이 q를 넘는 교과서 수: marginal {(over['fdr_marginal'] > a.q).sum()}개, "
          f"mondrian {(over['fdr_mondrian'] > a.q).sum()}개 (교과서 {len(over)}개)")


def cmd_synth(a):
    rng = np.random.default_rng(a.seed)
    np.random.seed(a.seed)
    s_ids, Hs, _ = load_hidden(a.syn_hidden, a.layer)
    syn = {r["id"]: r for r in read_jsonl(a.syn)}
    ycor = np.array([1 - syn[i]["error"] for i in s_ids])
    etype = np.array([syn[i].get("error_type") if syn[i]["error"] else None for i in s_ids], dtype=object)
    (Z,) = pca_space([Hs], a.pca, a.seed)
    freq = pd.Series([t for t in etype if t is not None]).value_counts()

    leak = defaultdict(list)
    tot = []
    for rep in range(a.reps):
        perm = rng.permutation(len(s_ids))
        tr, cal, te = np.array_split(perm, 3)
        m = probe(Z[tr], 1 - ycor[tr])  # 오류 = 1
        mu = 1 - m.predict_proba(Z)[:, 1]
        sel = te[select(mu[cal], ycor[cal], mu[te], a.q)]
        tot.append({"rep": rep, "fdp": fdp(sel, ycor), "n_sel": len(sel)})
        chosen = set(sel)
        for t in freq.index:
            tt = te[etype[te] == t]
            if len(tt):
                leak[t].append(np.mean([i in chosen for i in tt]))
    per = pd.DataFrame({"freq": freq, "leak_rate": {t: np.mean(v) for t, v in leak.items()}}).sort_values("freq")
    rho, p = spearmanr(per["freq"], per["leak_rate"])
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    per.to_csv(out / "conformal_synth_leak.csv")
    t = pd.DataFrame(tot)
    print(f"q = {a.q}, 반복 {a.reps}번: 전체 FDR {t['fdp'].mean():.3f}, 평균 통과 {t['n_sel'].mean():.0f}개")
    print(per.round(3).to_string())
    tail = per["freq"] <= per["freq"].median()
    print(f"\n꼬리 유형 평균 leak {per.loc[tail, 'leak_rate'].mean():.3f}, 머리 유형 평균 leak "
          f"{per.loc[~tail, 'leak_rate'].mean():.3f}, 빈도 vs leak Spearman {rho:.3f} (p={p:.3g})")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("real")
    r.add_argument("--data", required=True)
    r.add_argument("--scores", nargs="+", required=True)
    r.add_argument("--one-per-problem", action="store_true")
    s = sub.add_parser("synth")
    s.add_argument("--syn-hidden", required=True)
    s.add_argument("--syn", required=True)
    s.add_argument("--layer", type=int, default=1)
    s.add_argument("--pca", type=int, default=64)
    for p in (r, s):
        p.add_argument("--q", type=float, default=0.2)
        p.add_argument("--reps", type=int, default=200)
        p.add_argument("--seed", type=int, default=0)
        p.add_argument("--out", default="results/tail")
    a = ap.parse_args()
    {"real": cmd_real, "synth": cmd_synth}[a.cmd](a)


if __name__ == "__main__":
    main()
