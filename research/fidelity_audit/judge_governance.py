"""judge를 'AUC가 높은가'가 아니라 '사람 검토를 얼마나 줄이면서 믿을 수 있는가'로 본다. GPU 필요 없음.

데이터마다, judge마다 아래 지표를 낸다. 괄호는 그 지표가 답하는 질문이다.
  auc            순위를 얼마나 잘 매기나 (참고용)
  review@r95     오류의 95%를 잡으려면 전체 명제 중 몇 %를 사람이 봐야 하나   (사람 몫)
  review@r99     같은 기준, 99%
  review_excess  review@r95 - 0.95 x 오류율. 오류만 골라 보는 완벽한 judge 대비 사람이 더 보는 몫
                 (데이터마다 오류율이 달라서 review@r95만으로는 데이터끼리 비교가 안 된다)
  escape@prev    오류 개수만큼만 사람이 볼 때 놓치는 오류 비율                  (빈틈)
  flag_prec@r95  위 95% 기준에서 사람에게 넘긴 것 중 실제 오류 비율            (검토자 시간 낭비)
  e_aurc         risk-coverage 곡선 아래 넓이(AURC)에서 완벽한 순위의 AURC를 뺀 값 (Geifman et al., 2019).
                 점수가 낮은 것부터 자동 통과시킬 때 통과 집합의 오류율 평균이고, 오류율 영향을 뺀 것이다
  ece, brier     점수를 확률로 믿어도 되나 (p_err가 확률인 judge만 의미 있음)
  need_pct       PPI audit에서 필요한 사람 라벨 비율 100(1 - rho^2) (작을수록 좋음)
  worst_auc      그룹(노이즈 크기 구간, 출처 등) 중 가장 나쁜 AUC                (어디서 무너지나)

review@r, escape@rev는 임계값을 정하지 않아도 되는 지표라 judge 간 공정하게 비교할 수 있다.
--groups로 noise_probe.py의 noise_*.csv를 주면 노이즈 크기 4분위로 worst_auc를 잰다.

사용:
  python judge_governance.py --sets pnv=data/pnv.jsonl:scores cc=data/cc.jsonl:scores_cc \
      --judges direct14b=q14b_strict.jsonl frx8b=frx8b.jsonl \
      --groups pnv=results/noise/noise_pnv.csv --out results/governance
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from data import read_jsonl


class Metrics:
    def __init__(self, y, s):
        ok = ~np.isnan(s)
        self.y, self.s = y[ok].astype(int), s[ok]

    def review_at_recall(self, r):
        # 점수 높은 순으로 사람에게 넘길 때, 오류의 r을 잡는 데 필요한 검토 비율
        o = np.argsort(-self.s, kind="stable")
        cum = np.cumsum(self.y[o])
        k = np.searchsorted(cum, np.ceil(r * self.y.sum())) + 1
        return k / len(self.y), self.y[o][:k].mean()

    def escape_at_review(self, q):
        o = np.argsort(-self.s, kind="stable")
        k = int(round(q * len(self.y)))
        return 1 - self.y[o][:k].sum() / self.y.sum()

    def aurc(self, order=None):
        # 점수 낮은(오류 아닐 것 같은) 것부터 자동 통과. 통과 집합 크기마다 그 안의 오류율
        o = np.argsort(self.s, kind="stable") if order is None else order
        risk = np.cumsum(self.y[o]) / np.arange(1, len(self.y) + 1)
        return risk.mean()

    def e_aurc(self):
        return self.aurc() - self.aurc(np.argsort(self.y, kind="stable"))

    def ece(self, bins=10):
        if self.s.min() < 0 or self.s.max() > 1:
            return np.nan
        edges = np.linspace(0, 1, bins + 1)
        idx = np.clip(np.digitize(self.s, edges) - 1, 0, bins - 1)
        return sum(abs(self.y[idx == b].mean() - self.s[idx == b].mean()) * (idx == b).mean()
                   for b in range(bins) if (idx == b).any())

    def row(self):
        rv95, pr95 = self.review_at_recall(.95)
        rv99, _ = self.review_at_recall(.99)
        r = np.corrcoef(self.s, self.y)[0, 1]
        prev = self.y.mean()
        return {"prev": prev, "auc": roc_auc_score(self.y, self.s), "review@r95": rv95, "review@r99": rv99,
                "review_excess": rv95 - 0.95 * prev, "escape@prev": self.escape_at_review(prev),
                "flag_prec@r95": pr95, "e_aurc": self.e_aurc(),
                "ece": self.ece(), "brier": np.mean((self.s - self.y) ** 2) if self.s.max() <= 1 else np.nan,
                "need_pct": 100 * (1 - r ** 2)}


def load_set(data_path, score_dir, judges):
    recs = read_jsonl(data_path)
    ids = [r["id"] for r in recs]
    pos = {i: k for k, i in enumerate(ids)}
    y = np.array([r["error"] for r in recs])
    scores = {}
    for j, fn in judges.items():
        p = Path(score_dir) / fn
        if not p.exists():
            continue
        s = np.full(len(ids), np.nan)
        for x in read_jsonl(p):
            k = pos.get(x["id"])
            if k is not None and x.get("p_err") is not None:
                s[k] = x["p_err"]
        if np.mean(~np.isnan(s)) >= 0.95:
            scores[j] = s
    return ids, y, scores


def worst_group(y, s, groups):
    ok_idx = np.flatnonzero(y == 0)
    res = {}
    for g in sorted(set(groups[y == 1]) - {None}):
        e = np.flatnonzero((y == 1) & (groups == g))
        if len(e) < 20:
            continue
        v = np.r_[s[e], s[ok_idx]]
        t = np.r_[np.ones(len(e)), np.zeros(len(ok_idx))]
        keep = ~np.isnan(v)
        res[g] = roc_auc_score(t[keep], v[keep])
    if not res:
        return np.nan, None
    g = min(res, key=res.get)
    return res[g], g


def noise_groups(ids, csv):
    d = pd.read_csv(csv).set_index("id")["d_rel"]
    v = d.reindex(ids).values
    e = v[~np.isnan(v) & (v > 0)]
    if len(e) < 40:
        return None
    q = np.quantile(e, [.25, .5, .75])
    return np.array([None if np.isnan(x) or x == 0 else f"noise_q{int(np.digitize(x, q)) + 1}" for x in v], dtype=object)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="+", required=True, help="이름=데이터:점수폴더")
    ap.add_argument("--judges", nargs="+", required=True, help="이름=점수파일이름")
    ap.add_argument("--groups", nargs="*", default=[], help="이름=noise_*.csv (노이즈 크기 구간으로 worst_auc)")
    ap.add_argument("--out", default="results/governance")
    a = ap.parse_args()

    judges = dict(x.split("=", 1) for x in a.judges)
    gfiles = dict(x.split("=", 1) for x in a.groups)
    rows = []
    for x in a.sets:
        name, rest = x.split("=", 1)
        d, sd = rest.rsplit(":", 1)
        ids, y, scores = load_set(d, sd, judges)
        groups = noise_groups(ids, gfiles[name]) if name in gfiles else None
        for j, s in scores.items():
            row = {"set": name, "judge": j, **Metrics(y, s).row()}
            if groups is not None:
                row["worst_auc"], row["worst_group"] = worst_group(y, s, groups)
            rows.append(row)

    df = pd.DataFrame(rows)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "governance.csv", index=False)
    show = ["prev", "auc", "review@r95", "review_excess", "escape@prev", "flag_prec@r95", "e_aurc", "ece", "need_pct"]
    if "worst_auc" in df:
        show.append("worst_auc")
    for name, g in df.groupby("set", sort=False):
        print(f"\n[{name}]  (review, escape, e_aurc, ece, need_pct는 작을수록 좋음)")
        print(g.set_index("judge")[show].round(3).to_string())

    # 지표마다 1등 judge가 같은지
    better_low = {"review@r95", "review_excess", "escape@prev", "e_aurc", "ece", "need_pct"}
    best = []
    for name, g in df.groupby("set", sort=False):
        r = {"set": name}
        for m in show[1:]:
            col = g.set_index("judge")[m].dropna()
            if len(col):
                r[m] = col.idxmin() if m in better_low else col.idxmax()
        best.append(r)
    bt = pd.DataFrame(best)
    bt.to_csv(out / "best_by_metric.csv", index=False)
    print("\n지표별 1등 judge")
    print(bt.to_string(index=False))
    print("\n저장:", out)


if __name__ == "__main__":
    main()
