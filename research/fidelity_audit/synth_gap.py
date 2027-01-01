"""합성 오류로 학습한 judge(FormalRx)가 실제 오류에서 얼마나 쓸모 있는지 본다. GPU 필요 없음.

judge마다
  - 합성 오류(FormalRx-Test)와 실제 오류(ProofNetVerif)에서의 AUC
  - 실제 오류에서 rho와 필요한 human label 이론값 1 - rho^2
  - 합성과 실제의 점수 분포 차이: 오류인 명제끼리, 맞는 명제끼리 따로 잰 Wasserstein-1 거리
    (두 데이터의 오류 비율이 달라서 섞어서 재면 비율 차이까지 거리에 들어간다)
  - 기존 judge(direct, back-translation)와의 순위 상관
  - 기존 judge에 더했을 때 AUC와 1 - rho^2가 얼마나 바뀌는지, 문제 단위 bootstrap 95% 구간
    (같은 문제의 Lean 후보는 서로 비슷하니 문제를 단위로 다시 뽑는다)

사용:
  python synth_gap.py --data data/pnv.jsonl --syn data/frx_test.jsonl \
      --base direct=scores/q14b_strict.jsonl backtrans=scores/q14b_backtrans.jsonl \
      --judge FormalRx-1.7B=scores/frx1.7B.jsonl,scores/frx1.7B_on_frxtest.jsonl \
              FormalRx-4B=scores/frx4b.jsonl,scores/frx4b_on_frxtest.jsonl \
              FormalRx-8B=scores/frx8b.jsonl,scores/frx8b_on_frxtest.jsonl \
      --out results/formalrx
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata, wasserstein_distance
from sklearn.metrics import roc_auc_score

from data import read_jsonl


def scores(path, ids):
    d = {r["id"]: r["p_err"] for r in read_jsonl(path)}
    return np.array([d[i] for i in ids])


def rank(v):
    return rankdata(v) / len(v)


def needed(p, y):
    return 100 * (1 - np.corrcoef(p, y)[0, 1] ** 2)


class ProblemBootstrap:
    def __init__(self, problems, reps, seed):
        problems = np.asarray(problems)
        self.groups = [np.flatnonzero(problems == p) for p in np.unique(problems)]
        self.reps, self.rng = reps, np.random.default_rng(seed)

    def diff(self, y, a, b):
        """b - a 의 AUC 차이와 1 - rho^2 감소량(a - b), 각각 95% 구간."""
        auc, drop = [], []
        for _ in range(self.reps):
            pick = np.concatenate([self.groups[k] for k in self.rng.integers(0, len(self.groups), len(self.groups))])
            yy = y[pick]
            auc.append(roc_auc_score(yy, b[pick]) - roc_auc_score(yy, a[pick]))
            drop.append(needed(a[pick], yy) - needed(b[pick], yy))
        return np.percentile(auc, [2.5, 97.5]), np.percentile(drop, [2.5, 97.5])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--syn", required=True)
    ap.add_argument("--base", nargs="+", required=True, help="이름=경로")
    ap.add_argument("--judge", nargs="+", required=True, help="이름=실제경로,합성경로")
    ap.add_argument("--out", default="results/formalrx")
    ap.add_argument("--reps", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    recs = read_jsonl(a.data)
    ids = [r["id"] for r in recs]
    y = np.array([r["error"] for r in recs])
    syn = read_jsonl(a.syn)
    syn_ids = [r["id"] for r in syn]
    ys = np.array([r["error"] for r in syn])

    base = {k: scores(p, ids) for k, p in (s.split("=", 1) for s in a.base)}
    base_mix = np.mean([rank(v) for v in base.values()], 0)
    boot = ProblemBootstrap([r["informal"] for r in recs], a.reps, a.seed)

    rows = []
    for item in a.judge:
        name, paths = item.split("=", 1)
        real_path, syn_path = paths.split(",")
        f, fs = scores(real_path, ids), scores(syn_path, syn_ids)
        mix = np.mean([rank(v) for v in base.values()] + [rank(f)], 0)
        ci_auc, ci_drop = boot.diff(y, base_mix, mix)
        row = {"judge": name,
               "auc_synthetic": roc_auc_score(ys, fs), "auc_real": roc_auc_score(y, f),
               "rho_real": np.corrcoef(f, y)[0, 1], "needed_pct_real": needed(f, y),
               "w1_errors": wasserstein_distance(fs[ys == 1], f[y == 1]),
               "w1_correct": wasserstein_distance(fs[ys == 0], f[y == 0]),
               "mean_err_syn": fs[ys == 1].mean(), "mean_err_real": f[y == 1].mean(),
               "mean_ok_syn": fs[ys == 0].mean(), "mean_ok_real": f[y == 0].mean()}
        for k, v in base.items():
            row[f"rank_corr_{k}"] = np.corrcoef(rank(f), rank(v))[0, 1]
        row.update({"auc_base": roc_auc_score(y, base_mix), "auc_base_plus": roc_auc_score(y, mix),
                    "auc_gain_lo": ci_auc[0], "auc_gain_hi": ci_auc[1],
                    "needed_base": needed(base_mix, y), "needed_base_plus": needed(mix, y),
                    "needed_drop_lo": ci_drop[0], "needed_drop_hi": ci_drop[1]})
        rows.append(row)
        print(f"{name} 끝")

    df = pd.DataFrame(rows)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "synth_gap.csv", index=False)
    print(df.round(3).T.to_string())
    print(f"\n결과: {out}/synth_gap.csv")


if __name__ == "__main__":
    main()
