"""judge 순위가 데이터마다 같은지 본다. GPU 필요 없음.

데이터 세트마다 judge별 AUC를 구하고, 두 세트의 AUC 순위가 얼마나 같은지 Kendall tau로 잰다.
CI는 세트마다 따로 cluster bootstrap (ProofNetVerif는 같은 문제의 후보 10개를 한 덩어리로).
judge 점수 파일 이름은 세트마다 같다고 보고, 세트의 점수 폴더에서 찾는다. 없으면 그 세트에서 뺀다.

사용:
  python rank_compare.py \
      --sets pnv=data/pnv.jsonl:scores cc=data/cc.jsonl:scores_cc cc_noov=data/cc_noov.jsonl:scores_cc \
             frx=data/frx_s1000.jsonl:scores_frx \
      --judges direct14b=q14b_strict.jsonl backtrans14b=q14b_backtrans.jsonl ... \
      --synthetic frx --out results/rank_compare
"""
import argparse
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import kendalltau, rankdata

from data import read_jsonl


def auc(y, s):
    # Mann-Whitney, 동점은 평균 순위
    r = rankdata(s)
    n1 = y.sum()
    n0 = len(y) - n1
    return (r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)


def cluster_of(r):
    if "problem" in r:
        return r["problem"]
    return r["id"].rsplit("-", 1)[0] if "|" in r["id"] else r["id"]


class EvalSet:
    def __init__(self, name, data_path, score_dir, judges, min_cover):
        self.name = name
        recs = read_jsonl(data_path)
        ids = [r["id"] for r in recs]
        pos = {i: k for k, i in enumerate(ids)}
        self.y = np.array([r["error"] for r in recs])
        _, self.cl = np.unique([cluster_of(r) for r in recs], return_inverse=True)
        self.members = [np.flatnonzero(self.cl == c) for c in range(self.cl.max() + 1)]
        self.scores = {}
        for j, fn in judges.items():
            p = Path(score_dir) / fn
            if not p.exists():
                continue
            s = np.full(len(ids), np.nan)
            for x in read_jsonl(p):
                k = pos.get(x["id"])
                if k is not None and x.get("p_err") is not None:
                    s[k] = x["p_err"]
            cover = np.mean(~np.isnan(s))
            if cover < min_cover:
                print(f"  [{name}] {j}: 점수가 {cover:.0%}만 있어서 뺌")
                continue
            self.scores[j] = s
        print(f"[{name}] n={len(ids)} 오류율={self.y.mean():.3f} 문제 수={self.cl.max() + 1} judge {len(self.scores)}개")

    def aucs(self, idx=None):
        out = {}
        for j, s in self.scores.items():
            y, v = (self.y, s) if idx is None else (self.y[idx], s[idx])
            ok = ~np.isnan(v)
            out[j] = auc(y[ok], v[ok])
        return out

    def boot_idx(self, rng):
        # 문제 단위로 복원추출
        take = rng.integers(0, len(self.members), len(self.members))
        return np.concatenate([self.members[c] for c in take])


def tau(a, b, js):
    return kendalltau([a[j] for j in js], [b[j] for j in js]).statistic


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="+", required=True, help="이름=데이터:점수폴더")
    ap.add_argument("--judges", nargs="+", required=True, help="이름=점수파일이름")
    ap.add_argument("--synthetic", default="frx", help="합성 세트 이름 (best judge 일치 확인용)")
    ap.add_argument("--min-cover", type=float, default=0.95)
    ap.add_argument("--reps", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/rank_compare")
    a = ap.parse_args()

    judges = dict(x.split("=", 1) for x in a.judges)
    sets = {}
    for x in a.sets:
        name, rest = x.split("=", 1)
        d, sd = rest.rsplit(":", 1)
        sets[name] = EvalSet(name, d, sd, judges, a.min_cover)

    point = {n: s.aucs() for n, s in sets.items()}
    rng = np.random.default_rng(a.seed)
    boots = {n: [] for n in sets}
    for b in range(a.reps):
        for n, s in sets.items():
            boots[n].append(s.aucs(s.boot_idx(rng)))
        print(f"\rbootstrap {b + 1}/{a.reps}", end="", flush=True)
    print()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    rows = []
    for n, s in sets.items():
        rk = pd.Series(point[n]).rank(ascending=False)
        for j in s.scores:
            bs = np.array([x[j] for x in boots[n]])
            rows.append({"set": n, "judge": j, "auc": point[n][j], "lo": np.quantile(bs, .025),
                         "hi": np.quantile(bs, .975), "rank": int(rk[j])})
    auc_df = pd.DataFrame(rows)
    auc_df.to_csv(out / "auc.csv", index=False)
    print(auc_df.pivot(index="judge", columns="set", values="auc").round(3).to_string())

    rows = []
    for p, q in combinations(sets, 2):
        js = sorted(set(sets[p].scores) & set(sets[q].scores))
        if len(js) < 4:
            continue
        t = tau(point[p], point[q], js)
        bt = np.array([tau(bp, bq, js) for bp, bq in zip(boots[p], boots[q])])
        best_same = np.mean([max(js, key=bp.get) == max(js, key=bq.get) for bp, bq in zip(boots[p], boots[q])])
        rows.append({"set_a": p, "set_b": q, "n_judges": len(js), "tau": t,
                     "lo": np.nanquantile(bt, .025), "hi": np.nanquantile(bt, .975),
                     "best_a": max(js, key=point[p].get), "best_b": max(js, key=point[q].get),
                     "p_same_best": best_same})
    tau_df = pd.DataFrame(rows)
    tau_df.to_csv(out / "tau.csv", index=False)
    print()
    print(tau_df.round(3).to_string(index=False))

    # 미리 적은 예측 P1: 실제끼리의 tau가 합성-실제 tau보다 크다. 같은 bootstrap 표본에서 차이를 본다
    real = [n for n in sets if n != a.synthetic and not n.endswith("_noov")]
    if a.synthetic in sets and len(real) >= 2:
        r1, r2 = real[:2]
        js = sorted(set.intersection(*(set(sets[n].scores) for n in (r1, r2, a.synthetic))))
        d = [tau(b1, b2, js) - max(tau(b1, bs, js), tau(b2, bs, js))
             for b1, b2, bs in zip(boots[r1], boots[r2], boots[a.synthetic])]
        d0 = tau(point[r1], point[r2], js) - max(tau(point[r1], point[a.synthetic], js),
                                                 tau(point[r2], point[a.synthetic], js))
        lo, hi = np.nanquantile(d, [.025, .975])
        print(f"\nP1  tau({r1},{r2}) - max tau(실제,{a.synthetic}) = {d0:.3f}  [{lo:.3f}, {hi:.3f}]  judge {len(js)}개")
        pd.DataFrame([{"real_a": r1, "real_b": r2, "synthetic": a.synthetic, "n_judges": len(js),
                       "diff": d0, "lo": lo, "hi": hi}]).to_csv(out / "p1.csv", index=False)
    print("저장:", out)


if __name__ == "__main__":
    main()
