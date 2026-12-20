"""Lean 타입체크 결과로 certified 층을 만들어 오류율을 추정한다. GPU 필요 없음.

타입체크가 안 되는 명제는 오류로 확정하고(사람 라벨과 비교해 정밀도 1인지 먼저 확인한다),
human label은 나머지 명제에서만 뽑는다.
  theta = c + (1 - c) * theta_rest,   c = 타입체크 실패 비율 (라벨 없이 전체에서 안다)
같은 human label 수 n에서 비교하는 방법:
  classical            : 전체에서 무작위로 뽑고 사람 라벨만
  ppi++                : 전체에서 무작위로 뽑고 judge 점수로 PPI++
  ppi++_lean_feature   : judge 점수에서 타입체크 실패 명제를 1로 바꿔 PPI++ (층을 나누지 않고 점수에만 넣는 경우)
  certified_classical  : 나머지에서만 뽑고 사람 라벨만
  certified_ppi++      : 나머지에서만 뽑고 PPI++
judge 점수는 여러 파일의 순위 평균이다 (stack_auc.py, synth_gap.py와 같은 방식).

사용:
  python lean_ppi.py --data data/pnv.jsonl --lean scores/lean_typecheck.jsonl \
      --judges "direct+backtrans=scores/q14b_strict.jsonl,scores/q14b_backtrans.jsonl" \
               "direct+backtrans+formalrx8b=scores/q14b_strict.jsonl,scores/q14b_backtrans.jsonl,scores/frx8b.jsonl" \
      --out results/lean
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata

from data import read_jsonl
from estimators import ClassicalFPC, PPIPlusPlus, Estimate, Z95, _clip


def scores(path, ids, key="p_err"):
    d = {r["id"]: r[key] for r in read_jsonl(path)}
    return np.array([d[i] for i in ids])


class Certified:
    def __init__(self, cert, inner):
        self.cert = np.asarray(cert, bool)
        self.rest = np.flatnonzero(~self.cert)
        self.c = self.cert.mean()
        self.inner = inner

    def estimate(self, f, Y, lab_rest):
        """lab_rest: 나머지 명제 안에서의 순번."""
        e = self.inner.estimate(f[self.rest], Y[self.rest], lab_rest)
        w = 1 - self.c
        return _clip(Estimate(self.c + w * e.point, self.c + w * e.lo, self.c + w * e.hi, e.n_labels))


def run(y, f, cert, ns, reps, rng):
    f_lean = np.where(cert, 1.0, f)
    cls, pp = ClassicalFPC(), PPIPlusPlus()
    cert_cls, cert_pp = Certified(cert, ClassicalFPC()), Certified(cert, PPIPlusPlus())
    N, n_rest = len(y), int((~cert).sum())
    theta = y.mean()
    rows = []
    for n in ns:
        res = defaultdict(list)
        for _ in range(reps):
            lab = rng.choice(N, n, replace=False)
            res["classical"].append(cls.estimate(f, y, lab))
            res["ppi++"].append(pp.estimate(f, y, lab))
            res["ppi++_lean_feature"].append(pp.estimate(f_lean, y, lab))
            lab_r = rng.choice(n_rest, n, replace=False)
            res["certified_classical"].append(cert_cls.estimate(f, y, lab_r))
            res["certified_ppi++"].append(cert_pp.estimate(f, y, lab_r))
        mse0 = None
        for m, ests in res.items():
            pts = np.array([e.point for e in ests])
            mse = np.mean((pts - theta) ** 2)
            mse0 = mse if m == "classical" else mse0
            rows.append({"method": m, "n": n, "coverage": np.mean([e.covers(theta) for e in ests]),
                         "width": np.mean([e.width for e in ests]), "mse": mse,
                         "needed_pct": 100 * mse / mse0})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--lean", required=True)
    ap.add_argument("--judges", nargs="+", required=True, help='"이름=경로1,경로2,..."')
    ap.add_argument("--ns", type=int, nargs="+", default=[50, 100, 200, 400])
    ap.add_argument("--reps", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/lean")
    a = ap.parse_args()

    recs = read_jsonl(a.data)
    ids = [r["id"] for r in recs]
    y = np.array([r["error"] for r in recs], float)
    # np.array로 바꾸면 True/False가 numpy bool이 돼서 `is False`가 안 먹는다. 리스트로 둔다
    d = {r["id"]: r["well_typed"] for r in read_jsonl(a.lean)}
    wt = [d[i] for i in ids]
    cert = np.array([w is not None and not w for w in wt])
    print(f"타입체크 실패 {cert.sum()}개 ({cert.mean():.1%}), 그중 사람 라벨 오류 {int(y[cert].sum())}개, "
          f"판정 못 함 {sum(w is None for w in wt)}개")
    if y[cert].mean() < 1:
        print("주의: 타입체크 실패인데 사람 라벨이 '맞음'인 명제가 있다. certified 가정(정밀도 1)이 깨진다")

    rng = np.random.default_rng(a.seed)
    frames = []
    for item in a.judges:
        name, paths = item.split("=", 1)
        f = np.mean([rankdata(scores(p, ids)) / len(ids) for p in paths.split(",")], 0)
        df = run(y, f, cert, a.ns, a.reps, rng)
        df.insert(0, "judge", name)
        frames.append(df)
        print(f"{name} 끝")
    res = pd.concat(frames, ignore_index=True)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    res.to_csv(out / "lean_ppi.csv", index=False)
    for col in ["needed_pct", "coverage", "width"]:
        print(f"\n{col}\n", res.pivot_table(index=["judge", "method"], columns="n", values=col).round(3).to_string())
    print(f"\n결과: {out}/lean_ppi.csv")


if __name__ == "__main__":
    main()
