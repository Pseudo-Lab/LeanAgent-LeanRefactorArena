"""judge 점수 파일 여러 개의 AUC와, 여러 개를 합쳤을 때 judge가 얼마나 나아지는지 본다. GPU 필요 없음.

  - 점수별 AUC, 같은 문제(원문이 같은 Lean 후보끼리) 안에서 비교한 AUC
  - 점수 조합을 세 방식으로 합친 AUC와 rho, 이론상 필요한 human label 비율 1 - rho^2
      rank_mean : 점수별 순위를 평균 (학습 없음)
      logistic  : logit 점수로 logistic regression
      gbm       : gradient boosting (점수가 0 근처에 몰린 judge는 logistic이 잘 못 맞춘다)
    logistic, gbm은 같은 문제의 후보가 train/test에 나뉘지 않게 문제 단위 5-fold로 나눈다

사용:
  python stack_auc.py --data data/pnv.jsonl --out results/pmi_14b \
      --scores direct=scores/q14b_strict.jsonl backtrans=scores/q14b_backtrans.jsonl \
               pmi_lean=scores/q14b_pmi_lean.jsonl pmi_nl=scores/q14b_pmi_nl.jsonl cer=scores/q14b_formalalign_cer.jsonl \
      --combos direct,backtrans direct,backtrans,pmi_lean direct,backtrans,pmi_lean,pmi_nl,cer pmi_lean,pmi_nl,cer
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import GroupKFold, cross_val_predict

from data import read_jsonl


def logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def within_problem(v, groups):
    # 문제마다 평균을 빼서 문제 간 차이를 없앤다
    out = v.copy()
    for idx in groups.values():
        out[idx] = v[idx] - v[idx].mean()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--scores", nargs="+", required=True, help="이름=경로")
    ap.add_argument("--combos", nargs="*", default=[], help="쉼표로 묶은 이름")
    ap.add_argument("--out", default="results/stack")
    a = ap.parse_args()

    recs = read_jsonl(a.data)
    ids = [r["id"] for r in recs]
    y = np.array([r["error"] for r in recs])
    problem = [r["informal"] for r in recs]
    groups = defaultdict(list)
    for k, p in enumerate(problem):
        groups[p].append(k)
    groups = {p: np.array(v) for p, v in groups.items()}

    S = {}
    for item in a.scores:
        name, path = item.split("=", 1)
        d = {r["id"]: r["p_err"] for r in read_jsonl(path)}
        S[name] = np.array([d[i] for i in ids])

    def row(name, how, p):
        return {"scores": name, "combine": how, "auc": roc_auc_score(y, p),
                "auc_within_problem": roc_auc_score(y, within_problem(p, groups)), "rho": np.corrcoef(p, y)[0, 1]}

    rows = [row(name, "single", v) for name, v in S.items()]
    cv = GroupKFold(5)
    models = {"logistic": lambda: LogisticRegression(max_iter=1000),
              "gbm": lambda: HistGradientBoostingClassifier(max_depth=3, max_iter=200, learning_rate=0.05, random_state=0)}
    for combo in a.combos:
        names = combo.split(",")
        label = "+".join(names)
        rows.append(row(label, "rank_mean", np.mean([rankdata(S[n]) / len(y) for n in names], 0)))
        for how, make in models.items():
            X = np.column_stack([logit(S[n]) if how == "logistic" else S[n] for n in names])
            p = cross_val_predict(make(), X, y, cv=cv, groups=problem, method="predict_proba")[:, 1]
            rows.append(row(label, how, p))
    df = pd.DataFrame(rows)
    df["needed_pct_theory"] = 100 * (1 - df["rho"] ** 2)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "stack_auc.csv", index=False)
    print(df.round(3).to_string(index=False))
    print(f"\n결과: {out}/stack_auc.csv")


if __name__ == "__main__":
    main()
