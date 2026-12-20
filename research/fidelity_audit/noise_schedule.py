"""합성 오류의 노이즈 크기를 골라 probe를 학습시키면 실제 오류 탐지가 달라지는지 본다. GPU 필요 없음.

noise_probe.py로 잰 노이즈 크기(d_rel, 같은 문제의 가장 가까운 맞는 명제와의 거리)를 쓴다.
합성(FormalRx-Test)에서 같은 문제의 맞는 명제가 있어 크기를 잴 수 있는 오류만 쓰고, 중앙값으로 나눈다.
  small : 노이즈가 작은 절반에서만 뽑음 (최소 편집 위주, 지금 합성 벤치마크와 비슷)
  large : 노이즈가 큰 절반에서만 뽑음
  mixed : 둘에서 반씩
세 경우 모두 같은 수의 오류와 맞는 명제로 logistic probe를 학습하고(synth_probe.py와 같은 PCA 공간),
실제 ProofNetVerif 전체 AUC와 실제 노이즈 크기 4분위 구간별 AUC를 잰다.

실행 전 예측 (2026-12-18)
  1. large로 학습한 probe가 small보다 실제 전체 AUC가 높다. 실제 오류는 노이즈가 크기 때문
  2. 실제 노이즈가 가장 작은 구간(1구간)에서는 small이 large보다 낫거나 비슷하다
  3. mixed는 두 경우 사이이거나 둘보다 낫다
  (위 예측은 전체 중앙값으로 나눈 첫 실행 기준. 첫 실행에서 large가 오히려 약간 낮게 나왔고, large 쪽에
   Missing Premise처럼 원래 노이즈가 큰 유형이 몰리는 문제가 보여서 --within-type을 뒤에 추가했다)

사용:
  python noise_schedule.py --real-hidden hidden/pnv_q14b --syn-hidden hidden/frxtest_q14b \
      --noise-real results/noise/noise_pnv.csv --noise-syn results/noise/noise_frx.csv \
      --out results/noise_schedule
  python noise_schedule.py ... --within-type --out results/noise_schedule_wt
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

from synth_probe import load_hidden


class Schedules:
    def __init__(self, syn_noise, ok_idx, rng, types=None):
        self.rng = rng
        self.ok_idx = ok_idx
        idx, d = syn_noise[:, 0].astype(int), syn_noise[:, 1]
        self.med = np.median(d)
        if types is None:
            small = d <= self.med
        else:
            # 유형마다 노이즈 크기가 달라서(Missing Premise는 크고 Operator Confusion은 작다) 전체 중앙값으로 나누면
            # small/large가 유형 구성까지 달라진다. 유형 안에서 중앙값으로 나눠 유형 구성을 맞춘다
            t = types[idx]
            small = np.zeros(len(d), bool)
            for u in np.unique(t):
                m = t == u
                small[m] = d[m] <= np.median(d[m])
        self.small, self.large = idx[small], idx[~small]

    def draw(self, kind, n_err, n_ok):
        if kind == "small":
            err = self.rng.choice(self.small, n_err, replace=False)
        elif kind == "large":
            err = self.rng.choice(self.large, n_err, replace=False)
        else:
            h = n_err // 2
            err = np.r_[self.rng.choice(self.small, h, replace=False), self.rng.choice(self.large, n_err - h, replace=False)]
        ok = self.rng.choice(self.ok_idx, n_ok, replace=False)
        return err, ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real-hidden", required=True)
    ap.add_argument("--syn-hidden", required=True)
    ap.add_argument("--noise-real", required=True)
    ap.add_argument("--noise-syn", required=True)
    ap.add_argument("--layer", type=int, default=1)
    ap.add_argument("--pca", type=int, default=64)
    ap.add_argument("--n-err", type=int, default=200)
    ap.add_argument("--n-ok", type=int, default=200)
    ap.add_argument("--reps", type=int, default=50)
    ap.add_argument("--within-type", action="store_true", help="오류 유형 안에서 중앙값으로 small/large를 나눈다")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/noise_schedule")
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)

    r_ids, Hr, meta = load_hidden(a.real_hidden, a.layer)
    s_ids, Hs, _ = load_hidden(a.syn_hidden, a.layer)
    nr = pd.read_csv(a.noise_real).set_index("id")
    ns = pd.read_csv(a.noise_syn).set_index("id")
    y = nr.loc[r_ids, "error"].values
    d_real = nr.loc[r_ids, "d_rel"].values
    ys = ns.loc[s_ids, "error"].values
    d_syn = ns.loc[s_ids, "d_rel"].values

    allh = np.concatenate([Hr, Hs], 0)
    mu, sd = allh.mean(0), allh.std(0) + 1e-6
    pca = PCA(a.pca, random_state=a.seed).fit((allh - mu) / sd)
    Zr, Zs = pca.transform((Hr - mu) / sd), pca.transform((Hs - mu) / sd)

    has = np.flatnonzero((ys == 1) & ~np.isnan(d_syn) & (d_syn > 0))
    types = ns.loc[s_ids, "error_type"].fillna("NA").values if a.within_type else None
    sch = Schedules(np.c_[has, d_syn[has]], np.flatnonzero(ys == 0), rng, types)
    n_err = min(a.n_err, len(sch.small), len(sch.large))
    print(f"층 {meta['layers'][a.layer]}, 크기를 잴 수 있는 합성 오류 {len(has)}개 (중앙값 {sch.med:.3f}), 묶음당 오류 {n_err}개")

    # 실제 오류를 노이즈 크기 4분위로. 크기를 못 잰 실제 오류는 전체 AUC에만 들어간다
    er = np.flatnonzero((y == 1) & ~np.isnan(d_real) & (d_real > 0))
    q = np.quantile(d_real[er], [.25, .5, .75])
    rbin = np.digitize(d_real[er], q)
    okr = np.flatnonzero(y == 0)

    rows = []
    for kind in ["small", "large", "mixed"]:
        for r in range(a.reps):
            err, ok = sch.draw(kind, n_err, a.n_ok)
            X = np.concatenate([Zs[err], Zs[ok]])
            t = np.r_[np.ones(len(err)), np.zeros(len(ok))]
            s = LogisticRegression(max_iter=2000, C=0.1).fit(X, t).predict_proba(Zr)[:, 1]
            row = {"schedule": kind, "rep": r, "syn_d_rel_mean": float(d_syn[err].mean()), "auc_all": roc_auc_score(y, s)}
            for b in range(4):
                idx = er[rbin == b]
                row[f"auc_bin{b + 1}"] = roc_auc_score(np.r_[np.ones(len(idx)), np.zeros(len(okr))], np.r_[s[idx], s[okr]])
            rows.append(row)
        print(f"{kind} 끝")

    df = pd.DataFrame(rows)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "noise_schedule.csv", index=False)
    cols = ["syn_d_rel_mean", "auc_all", "auc_bin1", "auc_bin2", "auc_bin3", "auc_bin4"]
    print("\n학습 노이즈별 실제 AUC (평균, 괄호는 반복 간 표준편차). bin1 = 실제에서 가장 미묘한 오류")
    m, s = df.groupby("schedule")[cols].mean(), df.groupby("schedule")[cols].std()
    print((m.round(3).astype(str) + " (" + s.round(3).astype(str) + ")").to_string())

    # large - small 차이: 반복끼리 짝이 없으니 각 쪽을 복원추출해 평균 차이의 구간을 낸다
    diff = []
    L, S = df[df.schedule == "large"], df[df.schedule == "small"]
    for c in cols[1:]:
        bs = [rng.choice(L[c].values, len(L)).mean() - rng.choice(S[c].values, len(S)).mean() for _ in range(2000)]
        diff.append({"metric": c, "large_minus_small": L[c].mean() - S[c].mean(),
                     "lo": np.quantile(bs, .025), "hi": np.quantile(bs, .975)})
    dd = pd.DataFrame(diff)
    dd.to_csv(out / "large_minus_small.csv", index=False)
    print("\nlarge - small\n", dd.round(3).to_string(index=False))
    print("\n저장:", out)


if __name__ == "__main__":
    main()
