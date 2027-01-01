"""human label을 어떤 문제에 붙일지(sampling design)에 따라 오류율 구간이 얼마나 좁아지는지 비교한다. GPU 필요 없음.

지금까지는 라벨 붙일 명제를 무작위(SRS)로 뽑았다. 여기서는 같은 기대 라벨 수 n에서
  classical         : SRS, 사람 라벨만
  ppi++             : SRS, 심판 점수 사용 (기준)
  strat_book        : 수학 분야(문제 출처 교과서 Rudin, Munkres ...)별 stratified sampling, 비례 배분. 층 평균은 따로, lambda는 공통
  strat_score       : 심판 점수 순위로 5개 층을 나눠 비례 배분, 사람 라벨만
  active            : Zrnic & Candes (2024) 규칙. pi ∝ sqrt(f(1-f)) 인 Poisson sampling + HT
  active_pilot      : n의 20%를 먼저 무작위로 보고, 점수 구간별 (Y-f)^2 를 추정해 pi ∝ sqrt(그 값)으로 나머지를 뽑는다
  strat_score_ppi++ : strat_score처럼 뽑고 층 안에서 PPI++
심판 점수 파일이 2개 이상이면 평균 점수(ensemble_mean)에 대해 아래도 본다. 첫 두 파일의 판정(0.5 기준)이 같은지로 4개 그룹을 만든다
  (둘 다 오류 / 둘 다 정상 / 첫째만 오류 / 둘째만 오류)
  strat_agree_ppi++ : 그 4그룹으로 층화, 비례 배분, PPI++
  active_agree      : active_pilot과 같은데 점수 구간 대신 그 4그룹별로 (Y-f)^2 를 추정
을 비교한다. 결과의 needed_pct = 100 * MSE(방법) / MSE(classical) = classical과 같은 정밀도에 필요한 라벨 비율.

사용:
  python design.py --data data/pnv.jsonl --scores scores/q14b_strict.jsonl scores/q14b_backtrans.jsonl --out results/design_14b
"""
import argparse
import math
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from estimators import Z95, ClassicalFPC, Estimate, PPIPlusPlus, _clip
from simulate import Population


def ci(point, var, n):
    se = math.sqrt(max(var, 0.0))
    return _clip(Estimate(point, point - Z95 * se, point + Z95 * se, n))


class Strata:
    """층 번호 배열을 받아 비례 배분으로 층마다 SRS를 뽑는다. 층마다 최소 2개 (분산 추정에 필요)."""

    def __init__(self, labels):
        self.h = np.asarray(labels)
        self.groups = [np.flatnonzero(self.h == g) for g in np.unique(self.h)]
        self.W = np.array([len(g) for g in self.groups]) / len(self.h)

    def sample(self, n, rng):
        n_h = np.maximum(2, np.round(n * self.W).astype(int))
        return [rng.choice(g, min(k, len(g)), replace=False) for g, k in zip(self.groups, n_h)]

    def classical(self, Y, picks):
        point, var = 0.0, 0.0
        for g, s, w in zip(self.groups, picks, self.W):
            y = Y[s]
            point += w * y.mean()
            var += w ** 2 * (1 - len(s) / len(g)) * y.var(ddof=1) / len(s)
        return ci(point, var, sum(len(s) for s in picks))

    def ppi_pp(self, f, Y, picks):
        # 층이 작으면 층별 lambda가 흔들려서 lambda 하나를 모든 라벨로 정한다 (combined regression estimator)
        lab = np.concatenate(picks)
        vf = f[lab].var(ddof=1)
        lam = 0.0 if vf == 0 else float(np.clip(np.cov(Y[lab], f[lab], ddof=1)[0, 1] / vf, 0, 1))
        point, var = 0.0, 0.0
        for g, s, w in zip(self.groups, picks, self.W):
            point += w * (Y[s].mean() + lam * (f[g].mean() - f[s].mean()))
            var += w ** 2 * (1 - len(s) / len(g)) * (Y[s] - lam * f[s]).var(ddof=1) / len(s)
        return ci(point, var, len(lab))


def score_bins(f, k):
    # 점수가 거의 0/1에 몰려 있어 분위수 경계가 겹치므로 순위로 자른다
    order = np.argsort(f, kind="stable")
    b = np.empty(len(f), int)
    b[order] = np.arange(len(f)) * k // len(f)
    return b


class ActiveDesign:
    def __init__(self, mix=0.2, pilot_frac=0.2, bins=5, floor=0.02):
        self.mix, self.pilot_frac, self.bins, self.floor = mix, pilot_frac, bins, floor

    def _pi(self, w, budget):
        p = w / w.sum()
        p = (1 - self.mix) * p + self.mix / len(w)
        # 1로 잘린 만큼 나머지에 다시 나눠 줘야 기대 라벨 수가 budget과 같아진다
        pi = np.zeros_like(p)
        free = np.ones(len(p), bool)
        left = float(budget)
        while True:
            pi[free] = p[free] / p[free].sum() * left
            over = free & (pi >= 1)
            if not over.any():
                return pi
            pi[over] = 1.0
            free &= ~over
            left = budget - (~free).sum()

    def _ht(self, f, Y, pi, pool, known, rng):
        """pool 안에서 Poisson sampling. known(이미 라벨 본 명제)의 Y-f는 그대로 더한다."""
        N = len(f)
        d = Y - f
        hit = pool[rng.random(len(pool)) < pi]
        pi_hit = pi[np.isin(pool, hit)]
        point = f.mean() + (d[known].sum() + np.sum(d[hit] / pi_hit)) / N
        var = np.sum((1 - pi_hit) / pi_hit ** 2 * d[hit] ** 2) / N ** 2
        return ci(point, var, len(known) + len(hit))

    def plain(self, f, Y, n, rng):
        pool = np.arange(len(f))
        return self._ht(f, Y, self._pi(np.sqrt(f * (1 - f)) + 1e-6, n), pool, np.array([], int), rng)

    def pilot(self, f, Y, n, rng, bins):
        """bins: 명제마다 그룹 번호 (점수 구간이든 판정 일치 패턴이든)."""
        N = len(f)
        k = int(bins.max()) + 1
        n0 = max(2, int(self.pilot_frac * n))
        known = rng.choice(N, n0, replace=False)
        pool = np.setdiff1d(np.arange(N), known)
        # 파일럿에서 점수 구간별 E[(Y-f)^2]. 오류를 못 본 구간도 pi가 0이 되지 않게 floor
        e = np.full(k, self.floor)
        r2 = (Y[known] - f[known]) ** 2
        for b in range(k):
            m = bins[known] == b
            if m.any():
                e[b] = max(self.floor, r2[m].mean())
        return self._ht(f, Y, self._pi(np.sqrt(e[bins[pool]]), n - n0), pool, known, rng)


class DesignExperiment:
    def __init__(self, pop, books, seed=0):
        self.pop = pop
        self.Y = pop.Y
        self.books = Strata(books)
        self.rng = np.random.default_rng(seed)
        self.active = ActiveDesign()

    def run(self, f, n, reps, agree=None):
        Y, rng, N = self.Y, self.rng, len(self.Y)
        bins = score_bins(f, self.active.bins)
        by_score = Strata(bins)
        by_agree = Strata(agree) if agree is not None else None
        res = defaultdict(list)
        for _ in range(reps):
            lab = rng.choice(N, n, replace=False)
            res["classical"].append(ClassicalFPC().estimate(f, Y, lab))
            res["ppi++"].append(PPIPlusPlus().estimate(f, Y, lab))
            picks = self.books.sample(n, rng)
            res["strat_book_classical"].append(self.books.classical(Y, picks))
            res["strat_book_ppi++"].append(self.books.ppi_pp(f, Y, picks))
            picks = by_score.sample(n, rng)
            res["strat_score"].append(by_score.classical(Y, picks))
            res["strat_score_ppi++"].append(by_score.ppi_pp(f, Y, picks))
            res["active"].append(self.active.plain(f, Y, n, rng))
            res["active_pilot"].append(self.active.pilot(f, Y, n, rng, bins))
            if agree is not None:
                res["strat_agree_ppi++"].append(by_agree.ppi_pp(f, Y, by_agree.sample(n, rng)))
                res["active_agree"].append(self.active.pilot(f, Y, n, rng, agree))
        theta = Y.mean()
        rows = []
        for m, ests in res.items():
            pts = np.array([e.point for e in ests])
            rows.append({"method": m, "n": n, "coverage": np.mean([e.covers(theta) for e in ests]),
                         "width": np.mean([e.width for e in ests]), "mse": np.mean((pts - theta) ** 2),
                         "labels_used": np.mean([e.n_labels for e in ests])})
        df = pd.DataFrame(rows)
        df["needed_pct"] = 100 * df["mse"] / df.loc[df.method == "classical", "mse"].iloc[0]
        return df


def book_of(i):
    # "valid-Munkres|exercise_13_4b1-0" -> "Munkres" (valid/test는 합친다)
    return i.split("|")[0].split("-", 1)[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--scores", nargs="+", required=True)
    ap.add_argument("--out", default="results/design")
    ap.add_argument("--ns", type=int, nargs="+", default=[50, 100, 200, 400])
    ap.add_argument("--reps", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pop = Population(a.data, a.scores)
    exp = DesignExperiment(pop, [book_of(i) for i in pop.ids], a.seed)
    judges = dict(pop.judges)
    agree = None
    if len(judges) > 1:
        judges["ensemble_mean"] = pop.ensemble()
        f1, f2 = list(pop.judges.values())[:2]
        # 0: 둘 다 정상, 1: 둘째만 오류, 2: 첫째만 오류, 3: 둘 다 오류
        agree = 2 * (f1 >= 0.5).astype(int) + (f2 >= 0.5).astype(int)
        print("판정 일치 그룹 크기:", np.bincount(agree, minlength=4).tolist(),
              " 그룹별 실제 오류율:", [round(float(pop.Y[agree == g].mean()), 3) for g in range(4)])
    frames = []
    for name, f in judges.items():
        for n in a.ns:
            df = exp.run(f, n, a.reps, agree if name == "ensemble_mean" else None)
            df.insert(0, "judge", name)
            frames.append(df)
            print(f"{name} n={n} 끝")
    res = pd.concat(frames, ignore_index=True)
    res.to_csv(out / "design.csv", index=False)
    show = res.pivot_table(index=["judge", "method"], columns="n", values="needed_pct").round(0)
    cov = res.pivot_table(index=["judge", "method"], columns="n", values="coverage").round(3)
    print("\n필요한 사람 라벨 (classical = 100)\n", show.to_string())
    print("\ncoverage\n", cov.to_string())
    print(f"\n결과: {out}/design.csv")


if __name__ == "__main__":
    main()
