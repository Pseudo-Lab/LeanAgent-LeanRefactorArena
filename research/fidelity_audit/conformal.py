"""명제 하나하나에 대해 'Lean에 맞는 명제를 줬는가'를 FDR 보장 아래 판정하고,
여러 심판(직접 판정, 프롬프트 변형, 역번역)을 합친 점수로 오류율 추정도 다시 한다.

1) 교차검증 점수 합치기
   심판 점수 여러 개를 logistic stacking으로 합친다. 라벨이 필요하니 학습 분할에서만 맞춘다.

2) Conformal selection + BH (Bates et al. 2023; Jin & Candès 2023)
   "사람이 안 봐도 믿어도 되는 명제" 집합을 고른다.
   보장: 고른 것 중 실제로는 틀린 명제의 비율(FDR)이 기대값으로 alpha 이하.
   보정(calibration) 분할의 '틀린 명제'만 써서 conformal p-value를 만든다:
     p_j = (1 + #{보정 집합의 틀린 명제 i : s_i >= s_j}) / (틀린 명제 수 + 1)
   s는 '맞을 것 같은 정도'. p가 작으면 틀린 명제들과 닮지 않았다는 뜻.
   이 p-value들은 PRDS라 BH를 그대로 쓸 수 있다.

3) Cross-fit PPI (Zrnic & Candès 2024의 cross-prediction 방식)
   stacking 모델을 사람 라벨로 학습하면 같은 라벨로 PPI 보정을 하면 안 된다.
   라벨 표본을 K겹으로 나눠, 각 겹은 나머지로 학습한 모델로 예측하게 해서 문제를 피한다.

사용:
  python conformal.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/pnv_conformal
"""
import argparse
import math
from pathlib import Path

import numpy as np
import pandas as pd

from estimators import ClassicalFPC, Estimate, PPI, Z95, _clip
from simulate import Population

EPS = 1e-4


def logit(p):
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


class Stacker:
    """심판 점수들의 logit을 특징으로 쓰는 L2 logistic regression. Newton 방법으로 푼다."""

    def __init__(self, l2=1.0, iters=50):
        self.l2 = l2
        self.iters = iters
        self.w = None

    @staticmethod
    def _X(F):
        return np.column_stack([np.ones(len(F)), logit(F)])

    def fit(self, F, y):
        X = self._X(F)
        w = np.zeros(X.shape[1])
        R = self.l2 * np.eye(X.shape[1])
        R[0, 0] = 0.0
        for _ in range(self.iters):
            p = 1 / (1 + np.exp(-X @ w))
            g = X.T @ (p - y) + R @ w
            H = (X.T * (p * (1 - p))) @ X + R + 1e-8 * np.eye(len(w))
            step = np.linalg.solve(H, g)
            w -= step
            if np.max(np.abs(step)) < 1e-8:
                break
        self.w = w
        return self

    def predict(self, F):
        return 1 / (1 + np.exp(-self._X(F) @ self.w))


def conformal_pvalues(s_cal_null, s_test):
    """보정 집합의 틀린 명제 점수 s_cal_null 대비 test 점수의 conformal p-value. 동점은 보수적으로 센다."""
    srt = np.sort(s_cal_null)
    ge = len(srt) - np.searchsorted(srt, s_test, side="left")
    return (1 + ge) / (len(srt) + 1)


def benjamini_hochberg(p, alpha):
    m = len(p)
    order = np.argsort(p)
    ok = p[order] <= alpha * np.arange(1, m + 1) / m
    if not ok.any():
        return np.zeros(m, bool)
    k = np.max(np.flatnonzero(ok))
    sel = np.zeros(m, bool)
    sel[order[:k + 1]] = True
    return sel


class ConformalSelector:
    def __init__(self, alpha):
        self.alpha = alpha

    def select(self, s_cal, y_cal, s_test):
        """s: 맞을 것 같은 정도(클수록 faithful). y: 1 = 오류. 고른 test 명제 mask를 돌려준다."""
        p = conformal_pvalues(s_cal[y_cal == 1], s_test)
        return benjamini_hochberg(p, self.alpha)


class CrossFitPPI:
    """라벨 표본으로 stacking을 학습하면서도 PPI의 유효성을 지키는 cross-fit 추정 (유한 모집단 형태)."""
    name = "crossfit_ppi"

    def __init__(self, k=5, l2=1.0, seed=0):
        self.k = k
        self.l2 = l2
        self.rng = np.random.default_rng(seed)

    def estimate(self, F, Y, lab_idx):
        N, n = len(Y), len(lab_idx)
        folds = np.array_split(self.rng.permutation(lab_idx), self.k)
        unl = np.setdiff1d(np.arange(N), lab_idx)
        f = np.zeros(N)
        for j, fold in enumerate(folds):
            train = np.concatenate([folds[i] for i in range(self.k) if i != j])
            if len(np.unique(Y[train])) < 2:
                m = np.full(len(fold), Y[train].mean())
                f[fold] = m
                f[unl] += Y[train].mean() / self.k
                continue
            model = Stacker(self.l2).fit(F[train], Y[train])
            f[fold] = model.predict(F[fold])
            f[unl] += model.predict(F[unl]) / self.k
        d = Y[lab_idx] - f[lab_idx]
        point = f.mean() + d.mean()
        se = math.sqrt((1 - n / N) * d.var(ddof=1) / n)
        return _clip(Estimate(point, point - Z95 * se, point + Z95 * se, n))


class Experiment:
    def __init__(self, pop, seed=0):
        self.pop = pop
        self.names = list(pop.judges)
        self.F = np.column_stack([pop.judges[k] for k in self.names])
        self.Y = pop.Y
        self.rng = np.random.default_rng(seed)

    def _scores(self, train, idx):
        """비교할 점수들. 값이 클수록 faithful. stacking은 train 분할에서만 학습."""
        out = {name: 1 - self.F[idx, j] for j, name in enumerate(self.names)}
        out["mean"] = 1 - self.F[idx].mean(axis=1)
        if len(self.names) > 1:
            st = Stacker().fit(self.F[train], self.Y[train])
            out["stacked"] = 1 - st.predict(self.F[idx])
        return out

    def selection(self, alphas, n_train, n_cal, reps):
        N = len(self.Y)
        rows = []
        for r in range(reps):
            perm = self.rng.permutation(N)
            train, cal, test = perm[:n_train], perm[n_train:n_train + n_cal], perm[n_train + n_cal:]
            s_cal = self._scores(train, cal)
            s_test = self._scores(train, test)
            for name in s_cal:
                for a in alphas:
                    sel = ConformalSelector(a).select(s_cal[name], self.Y[cal], s_test[name])
                    naive = s_test[name] >= 0.5  # 보장 없는 단순 임계값, 비교용
                    for method, mask in [("conformal_bh", sel), ("naive_0.5", naive)]:
                        k = int(mask.sum())
                        fd = int((mask & (self.Y[test] == 1)).sum())
                        good = int((self.Y[test] == 0).sum())
                        rows.append({"rep": r, "score": name, "alpha": a, "method": method,
                                     "selected": k, "fdp": fd / max(k, 1),
                                     "power": (k - fd) / max(good, 1)})
        df = pd.DataFrame(rows)
        return df.groupby(["score", "method", "alpha"]).agg(
            fdr=("fdp", "mean"), power=("power", "mean"), selected=("selected", "mean")).reset_index()

    def crossfit_ppi(self, ns, reps):
        N = len(self.Y)
        theta = self.Y.mean()
        rows = []
        for n in ns:
            res = {"classical_fpc": [], "ppi_mean": [], "crossfit_ppi": []}
            for _ in range(reps):
                lab = self.rng.choice(N, n, replace=False)
                res["classical_fpc"].append(ClassicalFPC().estimate(self.F[:, 0], self.Y, lab))
                res["ppi_mean"].append(PPI().estimate(self.F.mean(axis=1), self.Y, lab))
                res["crossfit_ppi"].append(CrossFitPPI(seed=int(self.rng.integers(1 << 30))).estimate(self.F, self.Y, lab))
            for name, ests in res.items():
                pts = np.array([e.point for e in ests])
                rows.append({"method": name, "n": n,
                             "coverage": float(np.mean([e.covers(theta) for e in ests])),
                             "width": float(np.mean([e.width for e in ests])),
                             "rmse": float(np.sqrt(np.mean((pts - theta) ** 2)))})
        return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--scores", nargs="+", required=True)
    ap.add_argument("--out", default="results/conformal")
    ap.add_argument("--alphas", type=float, nargs="+", default=[0.05, 0.1, 0.2])
    ap.add_argument("--train-frac", type=float, default=0.2)
    ap.add_argument("--cal-frac", type=float, default=0.3)
    ap.add_argument("--ns", type=int, nargs="+", default=[50, 100, 200, 400])
    ap.add_argument("--reps", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pop = Population(a.data, a.scores)
    ex = Experiment(pop, a.seed)
    N = len(pop.Y)
    print(f"항목 {N}개, 오류율 {pop.theta:.3f}, 심판 {ex.names}")

    sel = ex.selection(a.alphas, int(a.train_frac * N), int(a.cal_frac * N), a.reps)
    sel.to_csv(out / "selection.csv", index=False)
    print("\n[명제별 판정] 믿어도 되는 명제 고르기: fdr는 alpha 이하여야 하고, power는 클수록 좋다")
    print(sel.round(3).to_string(index=False))

    ns = [n for n in a.ns if n < N // 2]
    cf = ex.crossfit_ppi(ns, a.reps)
    cf.to_csv(out / "crossfit_ppi.csv", index=False)
    print("\n[전체 오류율] 여러 심판을 합친 cross-fit PPI")
    print(cf.round(4).to_string(index=False))


if __name__ == "__main__":
    main()
