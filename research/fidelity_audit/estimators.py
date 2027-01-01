"""오류율 추정기들.

표기
  Y_i : 사람 라벨 (1 = 명제 오류). 비싸서 일부만 안다.
  f_i : 심판 점수 = 오류일 확률 (0~1). 전부 안다.
  theta : 전체 오류율 = mean(Y)

모든 추정기는 estimate(...) -> Estimate(point, lo, hi, n_labels) 를 돌려준다.
"""
import math
from dataclasses import dataclass

import numpy as np
from scipy import stats

Z95 = stats.norm.ppf(0.975)


@dataclass
class Estimate:
    point: float
    lo: float
    hi: float
    n_labels: int

    @property
    def width(self):
        return self.hi - self.lo

    def covers(self, theta):
        return self.lo <= theta <= self.hi


def _clip(e):
    return Estimate(e.point, max(0.0, e.lo), min(1.0, e.hi), e.n_labels)


class JudgeOnly:
    """사람 라벨 없이 심판만 믿는 경우. 편향 비교용 기준선이고 CI는 없다고 보면 된다."""
    name = "judge_only"

    def __init__(self, threshold=0.5):
        self.threshold = threshold

    def estimate(self, f, Y, lab_idx):
        p = float(np.mean(f >= self.threshold))
        return Estimate(p, p, p, 0)


class Classical:
    """사람이 본 n개만으로 Clopper-Pearson 정확 구간."""
    name = "classical_cp"

    def estimate(self, f, Y, lab_idx):
        y = Y[lab_idx]
        n, x = len(y), int(y.sum())
        lo = stats.beta.ppf(0.025, x, n - x + 1) if x > 0 else 0.0
        hi = stats.beta.ppf(0.975, x + 1, n - x) if x < n else 1.0
        return Estimate(x / n, lo, hi, n)


class ClassicalFPC:
    """사람 라벨만 쓰되 유한 모집단 보정(1 - n/N)을 넣은 Wald 구간. PPI와 공정하게 비교하려면 이쪽이 기준선."""
    name = "classical_fpc"

    def estimate(self, f, Y, lab_idx):
        N, n = len(f), len(lab_idx)
        y = Y[lab_idx]
        point = y.mean()
        se = math.sqrt((1 - n / N) * y.var(ddof=1) / n)
        return _clip(Estimate(point, point - Z95 * se, point + Z95 * se, n))


class PPI:
    """Angelopoulos et al. (2023)의 prediction-powered inference를 유한 모집단(벤치마크 N개)에 맞춘 형태.

    벤치마크 오류율은 '정해진 N개 명제 중 몇 %'라서 설계 기반(design-based)으로 본다.
    이 경우 PPI는 표본조사의 차분 추정량(difference estimator)과 같다.
      theta_hat = mean_all(f) + mean_labeled(Y - f)
      var       = (1 - n/N) * S^2(Y - f) / n        (mean_all(f)는 전부 알고 있어서 분산이 없다)
    """
    name = "ppi"

    def estimate(self, f, Y, lab_idx):
        N, n = len(f), len(lab_idx)
        d = Y[lab_idx] - f[lab_idx]
        point = f.mean() + d.mean()
        se = math.sqrt((1 - n / N) * d.var(ddof=1) / n)
        return _clip(Estimate(point, point - Z95 * se, point + Z95 * se, n))


class PPIPlusPlus:
    """PPI++ (Angelopoulos, Duchi, Zrnic 2023). 표본조사로 보면 회귀 추정량(regression estimator).

    심판을 얼마나 믿을지 lambda를 라벨 표본에서 정한다. 심판이 쓸모없으면 lambda -> 0.
      theta_hat = mean_lab(Y) + lambda * (mean_all(f) - mean_lab(f))
    """
    name = "ppi++"

    def estimate(self, f, Y, lab_idx):
        N, n = len(f), len(lab_idx)
        yl, fl = Y[lab_idx], f[lab_idx]
        var_f = fl.var(ddof=1)
        lam = 0.0 if var_f == 0 else np.cov(yl, fl, ddof=1)[0, 1] / var_f
        lam = float(np.clip(lam, 0.0, 1.0))
        point = yl.mean() + lam * (f.mean() - fl.mean())
        se = math.sqrt((1 - n / N) * (yl - lam * fl).var(ddof=1) / n)
        return _clip(Estimate(point, point - Z95 * se, point + Z95 * se, n))


class ActivePPI:
    """Zrnic & Candès (2024) active statistical inference. 표본조사로 보면 Poisson 표집 + Horvitz-Thompson.

    심판이 헷갈려하는(f가 0.5 근처인) 명제를 사람이 더 자주 보게 하고, 뽑힐 확률 pi_i로 나눠 편향을 없앤다.
    기대 라벨 수 = budget. lab_idx 대신 rng를 받아 스스로 뽑는다.
    """
    name = "active_ppi"

    def __init__(self, budget, mix=0.2):
        self.budget = budget
        self.mix = mix  # 균등 표집을 섞어 pi가 0에 가까워지는 것을 막는다

    def probs(self, f):
        u = np.sqrt(f * (1 - f)) + 1e-6
        u = u / u.sum()
        p = (1 - self.mix) * u + self.mix / len(f)
        return np.minimum(1.0, p * self.budget)

    def estimate(self, f, Y, rng):
        N = len(f)
        pi = self.probs(f)
        xi = rng.random(N) < pi
        d = Y - f
        point = f.mean() + np.sum(d[xi] / pi[xi]) / N
        var = np.sum((1 - pi[xi]) / pi[xi] ** 2 * d[xi] ** 2) / N ** 2
        se = math.sqrt(var)
        return _clip(Estimate(point, point - Z95 * se, point + Z95 * se, int(xi.sum())))


class CertifiedStratumPPI:
    """Lean으로 '확실한 오류'가 증명된 명제(반례, 증명 불가 등)는 사람이 볼 필요가 없다.

    certified: bool 배열. True인 명제는 Y=1이 확정이라고 가정한다 (정밀도 1).
    나머지 명제에서만 PPI를 하고 둘을 합친다.
      theta = |C|/N + (1 - |C|/N) * theta_rest
    """
    name = "certified_ppi"

    def __init__(self, certified):
        self.certified = np.asarray(certified, bool)
        self.inner = PPI()

    def estimate(self, f, Y, lab_idx):
        c = self.certified
        rest = np.flatnonzero(~c)
        pos = {j: k for k, j in enumerate(rest)}
        lab_rest = np.array([pos[i] for i in lab_idx if i in pos], int)
        e = self.inner.estimate(f[rest], Y[rest], lab_rest)
        w = 1 - c.mean()
        base = c.mean()
        return _clip(Estimate(base + w * e.point, base + w * e.lo, base + w * e.hi, e.n_labels))
