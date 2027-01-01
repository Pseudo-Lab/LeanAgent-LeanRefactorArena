"""정답(사람 라벨)을 전부 아는 데이터에서, 일부만 라벨이 있는 척 하고 추정기들을 비교한다.

보는 것
  coverage : 95% 구간이 진짜 오류율을 덮은 비율 (0.95 근처여야 '유효')
  width    : 구간 폭 (같은 사람 라벨 수에서 좁을수록 좋다)
  bias     : 점추정 - 진짜 값

사용:
  python simulate.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from data import read_jsonl
from estimators import (ActivePPI, CertifiedStratumPPI, Classical,
                        ClassicalFPC, JudgeOnly, PPI, PPIPlusPlus)


class Population:
    def __init__(self, data_path, score_paths):
        recs = read_jsonl(data_path)
        self.ids = [r["id"] for r in recs]
        self.Y = np.array([r["error"] for r in recs], float)
        idx = {i: k for k, i in enumerate(self.ids)}
        self.judges = {}
        for p in score_paths:
            rows = read_jsonl(p)
            name = rows[0].get("judge", Path(p).stem)
            f = np.full(len(self.ids), np.nan)
            for r in rows:
                if r["id"] in idx:
                    f[idx[r["id"]]] = r["p_err"]
            if np.isnan(f).any():
                print(f"[경고] {name}: 점수 없는 항목 {int(np.isnan(f).sum())}개는 0.5로 채움")
                f = np.where(np.isnan(f), 0.5, f)
            self.judges[name] = f

    @property
    def theta(self):
        return float(self.Y.mean())

    def ensemble(self):
        return np.mean(list(self.judges.values()), axis=0)


def auc(f, y):
    from scipy.stats import rankdata
    r = rankdata(f)
    n1 = y.sum()
    n0 = len(y) - n1
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def judge_report(pop):
    rows = []
    for name, f in list(pop.judges.items()) + [("ensemble", pop.ensemble())]:
        pred = f >= 0.5
        tp = int((pred & (pop.Y == 1)).sum())
        rows.append({"judge": name, "auc": auc(f, pop.Y),
                     "precision": tp / max(pred.sum(), 1), "recall": tp / pop.Y.sum(),
                     "judge_only_rate": float(pred.mean()), "true_rate": pop.theta})
    return pd.DataFrame(rows)


def run_ppi_grid(pop, f, ns, reps, cert_recalls, seed):
    rng = np.random.default_rng(seed)
    N = len(pop.Y)
    out = defaultdict(list)
    for n in ns:
        for _ in range(reps):
            lab = rng.choice(N, size=n, replace=False)
            for est in [JudgeOnly(), Classical(), ClassicalFPC(), PPI(), PPIPlusPlus()]:
                out[(est.name, n)].append(est.estimate(f, pop.Y, lab))
            out[("active_ppi", n)].append(ActivePPI(budget=n).estimate(f, pop.Y, rng))
            for r in cert_recalls:
                # Lean 인증은 여기선 시뮬레이션: 진짜 오류 중 비율 r을 정밀도 1로 잡는다고 가정
                cert = (pop.Y == 1) & (rng.random(N) < r)
                out[(f"certified_ppi(r={r})", n)].append(CertifiedStratumPPI(cert).estimate(f, pop.Y, lab))
    rows = []
    for (name, n), ests in out.items():
        pts = np.array([e.point for e in ests])
        rows.append({"method": name, "n_target": n,
                     "n_labels_mean": float(np.mean([e.n_labels for e in ests])),
                     "coverage": float(np.mean([e.covers(pop.theta) for e in ests])),
                     "width": float(np.mean([e.width for e in ests])),
                     "bias": float(pts.mean() - pop.theta),
                     "rmse": float(np.sqrt(np.mean((pts - pop.theta) ** 2)))})
    return pd.DataFrame(rows)


def plot(df, out):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    for name, g in df[df.method != "judge_only"].groupby("method"):
        g = g.sort_values("n_target")
        axes[0].plot(g.n_target, g.width, marker="o", label=name)
        axes[1].plot(g.n_target, g.coverage, marker="o", label=name)
    axes[0].set_xlabel("human labels"); axes[0].set_ylabel("mean CI width")
    axes[1].set_xlabel("human labels"); axes[1].set_ylabel("coverage"); axes[1].axhline(0.95, ls="--", c="gray")
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(out, dpi=150)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--scores", nargs="+", required=True)
    ap.add_argument("--out", default="results")
    ap.add_argument("--ns", type=int, nargs="+", default=[25, 50, 100, 200, 400])
    ap.add_argument("--reps", type=int, default=500)
    ap.add_argument("--cert-recalls", type=float, nargs="*", default=[0.1, 0.3, 0.5])
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pop = Population(a.data, a.scores)
    print(f"항목 {len(pop.Y)}개, 진짜 오류율 {pop.theta:.4f}, 심판 {len(pop.judges)}개")

    jr = judge_report(pop)
    jr.to_csv(out / "judges.csv", index=False)
    print(jr.round(3).to_string(index=False))

    f = pop.ensemble()
    grid = run_ppi_grid(pop, f, a.ns, a.reps, a.cert_recalls, a.seed)
    grid.sort_values(["n_target", "method"]).to_csv(out / "ppi_grid.csv", index=False)
    print(grid.sort_values(["n_target", "method"]).round(4).to_string(index=False))
    plot(grid, out / "ppi_grid.png")

    json.dump({"n": len(pop.Y), "theta": pop.theta, "judges": list(pop.judges)},
              open(out / "meta.json", "w"), ensure_ascii=False, indent=1)
    print(f"결과: {out}/")


if __name__ == "__main__":
    main()
