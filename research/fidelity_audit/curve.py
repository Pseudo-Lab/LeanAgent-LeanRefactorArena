"""심판 성능(AUC)에 따라 얻는 이득이 어떻게 달라지는지 심판별로 정리한다.

심판마다
  - 오류율 추정: PPI, PPI++ 가 사람 라벨만 쓸 때보다 라벨을 몇 배 아끼는지 (같은 RMSE 기준)
    이론값도 같이 낸다. PPI: Var(Y)/Var(Y-f), PPI++: 1/(1-rho^2)
  - 명제별 판정: conformal + BH로 FDR을 지키면서 고를 수 있는 faithful 명제 비율(power)
                 과 보정 없이 0.5로 자를 때의 실제 FDR

사용:
  python curve.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/curve
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from conformal import ConformalSelector
from estimators import ClassicalFPC, PPI, PPIPlusPlus
from simulate import Population, auc


class JudgeCurve:
    def __init__(self, pop, seed=0):
        self.pop = pop
        self.Y = pop.Y
        self.rng = np.random.default_rng(seed)

    def theory(self, f):
        y = self.Y
        rho = np.corrcoef(y, f)[0, 1]
        return {"eff_ppi_theory": y.var() / (y - f).var(), "eff_ppi++_theory": 1 / (1 - rho ** 2), "rho": rho}

    def estimation(self, f, n, reps):
        N, theta = len(self.Y), self.Y.mean()
        res = {"classical_fpc": [], "ppi": [], "ppi++": []}
        for _ in range(reps):
            lab = self.rng.choice(N, n, replace=False)
            for est in [ClassicalFPC(), PPI(), PPIPlusPlus()]:
                res[est.name].append(est.estimate(f, self.Y, lab))
        out = {}
        for name, ests in res.items():
            pts = np.array([e.point for e in ests])
            out[name] = {"coverage": np.mean([e.covers(theta) for e in ests]),
                         "width": np.mean([e.width for e in ests]),
                         "mse": np.mean((pts - theta) ** 2)}
        return out

    def selection(self, f, alpha, cal_frac, reps):
        N = len(self.Y)
        s = 1 - f
        fdr, power, naive_fdr, naive_power = [], [], [], []
        for _ in range(reps):
            perm = self.rng.permutation(N)
            k = int(cal_frac * N)
            cal, test = perm[:k], perm[k:]
            sel = ConformalSelector(alpha).select(s[cal], self.Y[cal], s[test])
            good = (self.Y[test] == 0)
            for mask, F, P in [(sel, fdr, power), (s[test] >= 0.5, naive_fdr, naive_power)]:
                m = int(mask.sum())
                bad = int((mask & ~good).sum())
                F.append(bad / max(m, 1))
                P.append((m - bad) / max(good.sum(), 1))
        return {"conf_fdr": np.mean(fdr), "conf_power": np.mean(power),
                "naive_fdr": np.mean(naive_fdr), "naive_power": np.mean(naive_power)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--scores", nargs="+", required=True)
    ap.add_argument("--out", default="results/curve")
    ap.add_argument("--n", type=int, default=100, help="사람 라벨 수")
    ap.add_argument("--reps", type=int, default=1000)
    ap.add_argument("--alpha", type=float, default=0.1)
    ap.add_argument("--cal-frac", type=float, default=0.5)
    ap.add_argument("--sel-reps", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pop = Population(a.data, a.scores)
    jc = JudgeCurve(pop, a.seed)
    judges = dict(pop.judges)
    judges["ensemble_mean"] = pop.ensemble()
    rows = []
    for name, f in judges.items():
        r = {"judge": name, "auc": auc(f, pop.Y)}
        r.update(jc.theory(f))
        est = jc.estimation(f, a.n, a.reps)
        base = est["classical_fpc"]["mse"]
        for m in ["ppi", "ppi++"]:
            r[f"eff_{m}"] = base / est[m]["mse"]
            r[f"cov_{m}"] = est[m]["coverage"]
            r[f"width_{m}"] = est[m]["width"]
        r["width_classical"] = est["classical_fpc"]["width"]
        r["cov_classical"] = est["classical_fpc"]["coverage"]
        r.update(jc.selection(f, a.alpha, a.cal_frac, a.sel_reps))
        rows.append(r)
        print(f"{name}: AUC {r['auc']:.3f}, PPI++ 필요한 사람 라벨 {100/r['eff_ppi++']:.0f}%, conformal power {r['conf_power']:.3f}")
    df = pd.DataFrame(rows).sort_values("auc")
    df.to_csv(out / "curve.csv", index=False)
    cols = ["judge", "auc", "rho", "eff_ppi", "eff_ppi_theory", "eff_ppi++", "eff_ppi++_theory",
            "cov_ppi++", "width_classical", "width_ppi++", "naive_fdr", "conf_fdr", "conf_power", "naive_power"]
    print(df[cols].round(3).to_string(index=False))

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 2, figsize=(10, 4))
        ax[0].scatter(df.auc, df["eff_ppi++"], label="PPI++ (empirical)")
        ax[0].scatter(df.auc, df["eff_ppi++_theory"], marker="x", label="PPI++ (theory)")
        ax[0].scatter(df.auc, df["eff_ppi"], marker="^", label="PPI (empirical)")
        ax[0].axhline(1, ls="--", c="gray")
        ax[0].set_xlabel("judge AUC"); ax[0].set_ylabel(f"label savings (x), n={a.n}"); ax[0].legend(fontsize=8)
        ax[1].scatter(df.auc, df.naive_fdr, label="threshold 0.5: FDR")
        ax[1].scatter(df.auc, df.conf_fdr, marker="x", label=f"conformal+BH: FDR (alpha={a.alpha})")
        ax[1].scatter(df.auc, df.conf_power, marker="^", label="conformal+BH: power")
        ax[1].axhline(a.alpha, ls="--", c="gray")
        ax[1].set_xlabel("judge AUC"); ax[1].legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(out / "curve.png", dpi=150)
    except ImportError:
        pass
    print(f"결과: {out}/")


if __name__ == "__main__":
    main()
