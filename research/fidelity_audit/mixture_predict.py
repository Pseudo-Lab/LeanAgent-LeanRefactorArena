"""노이즈 스펙트럼만으로 다른 데이터의 judge 성능과 순위를 예측할 수 있는지 본다. GPU 필요 없음.

혼합 공식
  오류를 노이즈 크기 구간 b로 나누면, 맞는 명제 집합이 같을 때
    AUC        = sum_b w_b * AUC_b            (AUC_b: 구간 b 오류 vs 맞는 명제 전체)
    TPR@FPR10  = sum_b w_b * TPR_b            (임계값은 맞는 명제 점수로만 정하므로 구간과 무관.
                                               동점이 있으면 ROC 보간으로 근사)
  w_b는 그 데이터 오류 중 구간 b의 비율, 즉 노이즈 스펙트럼이다.
  두 식은 정의에서 바로 나오는 항등식이다 (AUC와 TPR 모두 오류 하나하나에 대한 평균이라서).

예측
  source(ProofNetVerif)에서 judge별 구간 성능 AUC_b, TPR_b를 재고, target(ConsistencyCheck)의
  스펙트럼 w_b를 곱해 target 성능을 예측한다. 구간 경계는 source 오류의 노이즈 4분위로 고정한다.
  비교 기준은 스펙트럼을 무시하고 source 전체 성능을 그대로 쓰는 예측이다.
  가정: judge의 구간 성능은 데이터가 바뀌어도 같다 (맞는 명제 점수 분포가 비슷하다).

실행 전 예측 (2026-12-20)
  1. 스펙트럼으로 보정한 예측이 보정 안 한 예측보다 target 실제 순위와 더 맞는다 (Kendall tau가 더 크다)
  2. 보정한 예측의 평균 절대 오차가 더 작다

target 노이즈는 cc_noise.py가 잰 값을 쓴다 (ConsistencyCheck ProofNet 중 짝을 찾은 명제).
target 실제 성능도 같은 명제들로만 잰다.

--excess (주 분석으로 정함, 실행 전): 노이즈에서 그 데이터의 '맞는 명제 거리' 중앙값을 뺀다.
ConsistencyCheck는 공식 명제와 모델 후보를 비교해서 맞는 명제끼리도 거리가 0.255나 되고,
ProofNetVerif는 같은 모델 후보끼리라 0.094다. 표현 차이 몫을 빼야 두 데이터의 노이즈를 같은 눈금에 놓을 수 있다.
--excess 없이 돌린 결과도 함께 보고한다.

사용:
  python mixture_predict.py --source pnv=data/pnv.jsonl:scores:results/noise/noise_pnv.csv \
      --target cc=data/cc.jsonl:scores_cc:results/cc_noise/cc_noise.csv \
      --judges direct14b=q14b_strict.jsonl frx8b=frx8b.jsonl --excess --out results/mixture_excess
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import kendalltau
from sklearn.metrics import roc_auc_score, roc_curve

from data import read_jsonl


def tpr_at_fpr(s_err, s_ok, fpr=0.10):
    # 점수가 같은 값으로 몰린 judge(확률이 1.0 근처에 붙는 경우 등)는 임계값 하나로 자르면 0이 나온다.
    # ROC 곡선을 FPR=0.10에서 선형 보간한다 (동점을 무작위로 깨는 것과 기댓값이 같다)
    fp, tp, _ = roc_curve(np.r_[np.ones(len(s_err)), np.zeros(len(s_ok))], np.r_[s_err, s_ok])
    return float(np.interp(fpr, fp, tp))


class Side:
    def __init__(self, spec, judges, excess=False):
        self.name, rest = spec.split("=", 1)
        data, score_dir, noise = rest.split(":")
        recs = {r["id"]: r for r in read_jsonl(data)}
        nz = pd.read_csv(noise)
        if "set" in nz:
            nz = nz[nz["set"] == self.name] if (nz["set"] == self.name).any() else nz
        nz = nz[nz["id"].isin(recs)]
        self.ids = nz["id"].tolist()
        self.y = np.array([int(recs[i]["error"]) for i in self.ids])
        self.d = nz["d_rel"].values.astype(float)
        if excess:
            ok_col = nz["d_rel_ok_ok"] if "d_rel_ok_ok" in nz else nz.loc[nz["error"] == 0, "d_rel"]
            self.base = float(np.nanmedian(ok_col))
            self.d = self.d - self.base
        else:
            self.base = 0.0
        self.scores = {}
        for j, fn in judges.items():
            p = Path(score_dir) / fn
            if not p.exists():
                continue
            sc = {x["id"]: x["p_err"] for x in read_jsonl(p) if x.get("p_err") is not None}
            s = np.array([sc.get(i, np.nan) for i in self.ids])
            if np.mean(~np.isnan(s)) >= 0.95:
                self.scores[j] = s
        # 노이즈를 잰 오류와 맞는 명제 전체만 쓴다
        self.err = np.flatnonzero((self.y == 1) & ~np.isnan(self.d))
        self.ok = np.flatnonzero(self.y == 0)

    def bins(self, edges):
        return np.digitize(self.d[self.err], edges)

    def overall(self, j):
        s = self.scores[j]
        e, o = s[self.err], s[self.ok]
        return roc_auc_score(np.r_[np.ones(len(e)), np.zeros(len(o))], np.r_[e, o]), tpr_at_fpr(e, o)

    def by_bin(self, j, edges):
        s = self.scores[j]
        b = self.bins(edges)
        o = s[self.ok]
        out = []
        for k in range(len(edges) + 1):
            e = s[self.err[b == k]]
            if len(e) == 0:
                out.append((np.nan, np.nan))
                continue
            out.append((roc_auc_score(np.r_[np.ones(len(e)), np.zeros(len(o))], np.r_[e, o]), tpr_at_fpr(e, o)))
        return np.array(out)

    def weights(self, edges):
        b = self.bins(edges)
        return np.bincount(b, minlength=len(edges) + 1) / len(b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="이름=데이터:점수폴더:noise.csv")
    ap.add_argument("--target", required=True, help="이름=데이터:점수폴더:noise.csv")
    ap.add_argument("--judges", nargs="+", required=True)
    ap.add_argument("--excess", action="store_true", help="맞는 명제 거리 중앙값을 빼서 눈금을 맞춘다 (주 분석)")
    ap.add_argument("--reps", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/mixture")
    a = ap.parse_args()

    judges = dict(x.split("=", 1) for x in a.judges)
    src, tgt = Side(a.source, judges, a.excess), Side(a.target, judges, a.excess)
    js = sorted(set(src.scores) & set(tgt.scores))
    edges = np.quantile(src.d[src.err], [.25, .5, .75])
    w_src, w_tgt = src.weights(edges), tgt.weights(edges)
    print(f"source {src.name}: 오류 {len(src.err)}, 맞음 {len(src.ok)} / target {tgt.name}: 오류 {len(tgt.err)}, 맞음 {len(tgt.ok)}")
    print(f"기준선(맞는 명제 거리 중앙값) source {src.base:.3f}, target {tgt.base:.3f}" if a.excess else "기준선 보정 없음")
    print("구간 경계", np.round(edges, 3))
    print("스펙트럼 w  source", np.round(w_src, 3), " target", np.round(w_tgt, 3))

    rows = []
    for j in js:
        bb = src.by_bin(j, edges)
        so = src.overall(j)
        ta = tgt.overall(j)
        pred = np.nansum(bb * w_tgt[:, None], 0) / np.sum(w_tgt[~np.isnan(bb[:, 0])])
        rows.append({"judge": j, "src_auc": so[0], "pred_auc": pred[0], "tgt_auc": ta[0],
                     "src_tpr": so[1], "pred_tpr": pred[1], "tgt_tpr": ta[1]})
    df = pd.DataFrame(rows).set_index("judge")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "mixture_predict.csv")
    print("\n" + df.round(3).to_string())

    rng = np.random.default_rng(a.seed)
    summ = []
    for m in ["auc", "tpr"]:
        t_un = kendalltau(df[f"src_{m}"], df[f"tgt_{m}"]).statistic
        t_mx = kendalltau(df[f"pred_{m}"], df[f"tgt_{m}"]).statistic
        mae_un = np.mean(np.abs(df[f"src_{m}"] - df[f"tgt_{m}"]))
        mae_mx = np.mean(np.abs(df[f"pred_{m}"] - df[f"tgt_{m}"]))
        # target 명제를 복원추출해서 tau 차이(보정 - 보정 안 함)의 구간을 낸다. source 쪽 값은 고정
        diffs = []
        for _ in range(a.reps):
            ie = rng.choice(tgt.err, len(tgt.err))
            io = rng.choice(tgt.ok, len(tgt.ok))
            vals = []
            for j in js:
                s = tgt.scores[j]
                e, o = s[ie], s[io]
                vals.append(roc_auc_score(np.r_[np.ones(len(e)), np.zeros(len(o))], np.r_[e, o]) if m == "auc" else tpr_at_fpr(e, o))
            diffs.append(kendalltau(df[f"pred_{m}"], vals).statistic - kendalltau(df[f"src_{m}"], vals).statistic)
        lo, hi = np.nanquantile(diffs, [.025, .975])
        summ.append({"metric": m, "tau_unadjusted": t_un, "tau_mixture": t_mx, "tau_diff_lo": lo, "tau_diff_hi": hi,
                     "mae_unadjusted": mae_un, "mae_mixture": mae_mx, "n_judges": len(js)})
    sm = pd.DataFrame(summ)
    sm.to_csv(out / "mixture_summary.csv", index=False)
    print("\n예측 1, 2: 보정 안 함(source 전체 성능 그대로) vs 스펙트럼 보정")
    print(sm.round(3).to_string(index=False))
    print("\n저장:", out)


if __name__ == "__main__":
    main()
