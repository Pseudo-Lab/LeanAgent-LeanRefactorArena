"""합성 오류의 어떤 부분으로 학습하느냐에 따라 실제 오류에서 human label이 얼마나 줄어드는지, 그리고 그것이
합성과 실제 사이의 Wasserstein 거리와 어떤 관계인지 본다. GPU 필요 없음 (hidden.py가 뽑은 hidden state 사용).

절차
  1. 실제(ProofNetVerif)와 합성(FormalRx-Test) hidden state를 합쳐 표준화 + PCA (라벨 안 씀)
  2. 합성 오류 유형 28개 중 몇 개를 무작위로 고른 "합성 묶음"을 여러 개 만든다.
     묶음마다 오류 n_err개와 합성의 맞는 명제 n_ok개를 같은 수로 뽑아, 크기 차이가 결과에 섞이지 않게 한다
  3. 묶음마다 logistic probe를 합성 데이터로만 학습하고 실제 명제에 점수를 매긴다
  4. 실제 데이터에서 그 probe의 AUC, 1 - rho^2, 기존 judge(base)에 더했을 때 1 - rho^2가 줄어드는 양을 잰다
     더할 때는 순위 평균 대신 문제 단위 5-fold logistic regression으로 합친다. 순위 평균은 약한 probe에도
     같은 비중을 줘서 오히려 나빠지는데, 그러면 거리와의 관계가 '얼마나 해를 끼치나'로 바뀌어 버린다
  5. 묶음과 실제 사이의 sliced Wasserstein-1 거리를 잰다
       w_label_free : 합성 묶음 전체 vs 실제 전체 (실제 라벨 없이 계산 가능 = 감사 전에 쓸 수 있는 지표)
       w_errors     : 합성 오류 vs 실제 오류 (실제 라벨을 쓰는 분석용)
     추가로 미리 하나 정해 둔 판정 점수 공간(1차원)의 W1:
       w_score_label_free : probe 점수 분포, 학습에 안 쓴 같은 유형의 합성 명제 vs 실제 전체
       w_score_errors     : probe 점수 분포, 학습에 안 쓴 합성 오류 vs 실제 오류
     (hidden state 공간 거리가 아무 관계도 보이지 않아서, 결과를 보기 전에 이것 하나만 정해 한 번 더 본다.
      hidden state의 대부분 방향은 판정과 무관하니, 판정에 쓰는 방향 하나로 재면 관계가 보일 수 있다는 가설)
  6. 거리와 이득의 Spearman 상관

Wasserstein 계산은 POT (Python Optimal Transport, Flamary et al., JMLR 2021, MIT)를 쓴다.
  sliced: ot.sliced_wasserstein_distance(p=1),  1차원: ot.wasserstein_1d(p=1)

사용:
  python synth_probe.py --real-hidden hidden/pnv_q14b --syn-hidden hidden/frxtest_q14b \
      --data data/pnv.jsonl --syn data/frx_test.jsonl \
      --base scores/q14b_strict.jsonl scores/q14b_backtrans.jsonl --out results/synth_probe_L1
"""
import argparse
import glob
import json
from pathlib import Path

import numpy as np
import pandas as pd
import ot
from scipy.stats import rankdata, spearmanr
from sklearn.decomposition import PCA
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import GroupKFold, cross_val_predict

from data import read_jsonl


def load_hidden(folder, layer_pos):
    ids, hs = [], []
    for p in sorted(glob.glob(f"{folder}/part*.npz")):
        z = np.load(p)
        ids += list(z["ids"])
        hs.append(z["h"][:, layer_pos, :].astype(np.float32))
    meta = json.loads(Path(folder, "meta.json").read_text())
    return ids, np.concatenate(hs, 0), meta


def needed(p, y):
    return 100 * (1 - np.corrcoef(p, y)[0, 1] ** 2)


def rank(v):
    return rankdata(v) / len(v)


def logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def stack(cols, y, groups):
    X = np.column_stack([logit(c) for c in cols])
    return cross_val_predict(LogisticRegression(max_iter=1000), X, y, cv=GroupKFold(5), groups=groups,
                             method="predict_proba")[:, 1]


class SlicedW1:
    """고차원 분포 사이 Wasserstein-1을 무작위 방향 1차원 사영들의 W1 평균으로 근사한다 (POT 구현).
    묶음마다 같은 방향을 쓰도록 사영 행렬을 고정해 둔다."""

    def __init__(self, dim, n_proj, rng):
        d = rng.standard_normal((dim, n_proj))
        self.proj = d / np.linalg.norm(d, axis=0, keepdims=True)

    def __call__(self, a, b):
        return float(ot.sliced_wasserstein_distance(a, b, p=1, projections=self.proj))


def w1(a, b):
    return float(ot.wasserstein_1d(np.sort(a), np.sort(b), p=1))


class SyntheticBundles:
    def __init__(self, err_types, ok_idx, min_count, rng):
        self.rng = rng
        self.ok_idx = ok_idx
        self.by_type = {t: np.flatnonzero(err_types == t) for t in np.unique(err_types[err_types != None])}
        self.types = [t for t, v in self.by_type.items() if len(v) >= min_count]

    def draw(self, k_types, n_err, n_ok):
        """학습용과, 같은 유형에서 겹치지 않게 뽑은 확인용(held-out)을 같이 돌려준다."""
        types = list(self.rng.choice(self.types, k_types, replace=False))
        pool = self.rng.permutation(np.concatenate([self.by_type[t] for t in types]))
        n_tr = min(n_err, int(len(pool) * 0.7))
        err, err_ho = pool[:n_tr], pool[n_tr:n_tr + n_err]
        oks = self.rng.permutation(self.ok_idx)
        ok, ok_ho = oks[:n_ok], oks[n_ok:2 * n_ok]
        return types, err, ok, err_ho, ok_ho


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real-hidden", required=True)
    ap.add_argument("--syn-hidden", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--syn", required=True)
    ap.add_argument("--base", nargs="+", required=True)
    ap.add_argument("--layer", type=int, default=1, help="저장된 세 층 중 몇 번째 (0 중간, 1 3/4, 2 마지막)")
    ap.add_argument("--pca", type=int, default=64)
    ap.add_argument("--bundles", type=int, default=80)
    ap.add_argument("--n-err", type=int, default=300)
    ap.add_argument("--n-ok", type=int, default=300)
    ap.add_argument("--min-count", type=int, default=100, help="이보다 적은 오류 유형은 묶음에서 뺀다")
    ap.add_argument("--n-proj", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/synth_probe")
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)

    r_ids, Hr, meta = load_hidden(a.real_hidden, a.layer)
    s_ids, Hs, _ = load_hidden(a.syn_hidden, a.layer)
    real = {r["id"]: r for r in read_jsonl(a.data)}
    syn = {r["id"]: r for r in read_jsonl(a.syn)}
    y = np.array([real[i]["error"] for i in r_ids], float)
    ys = np.array([syn[i]["error"] for i in s_ids])
    etype = np.array([syn[i].get("error_type") if syn[i]["error"] else None for i in s_ids], dtype=object)
    base = np.mean([rank(np.array([d[i] for i in r_ids]))
                    for d in ({r["id"]: r["p_err"] for r in read_jsonl(p)} for p in a.base)], 0)
    groups = [real[i]["informal"] for i in r_ids]
    print(f"실제 {len(r_ids)}개, 합성 {len(s_ids)}개, 층 {meta['layers'][a.layer]}")

    # 라벨 없이 두 데이터를 합쳐 표준화와 PCA
    allh = np.concatenate([Hr, Hs], 0)
    mu, sd = allh.mean(0), allh.std(0) + 1e-6
    pca = PCA(a.pca, random_state=a.seed).fit((allh - mu) / sd)
    Zr, Zs = pca.transform((Hr - mu) / sd), pca.transform((Hs - mu) / sd)
    sw = SlicedW1(a.pca, a.n_proj, rng)
    bundles = SyntheticBundles(etype, np.flatnonzero(ys == 0), a.min_count, rng)
    print(f"묶음에 쓰는 오류 유형 {len(bundles.types)}개")

    rows = []
    need_base = needed(stack([base], y, groups), y)
    for b in range(a.bundles):
        k = int(rng.integers(1, min(8, len(bundles.types)) + 1))
        types, err, ok, err_ho, ok_ho = bundles.draw(k, a.n_err, a.n_ok)
        X = np.concatenate([Zs[err], Zs[ok]])
        t = np.r_[np.ones(len(err)), np.zeros(len(ok))]
        probe = LogisticRegression(max_iter=2000, C=0.1).fit(X, t)
        s = probe.predict_proba(Zr)[:, 1]
        # 학습에 안 쓴 같은 유형의 합성 명제에 매긴 점수
        s_err, s_ok = probe.predict_proba(Zs[err_ho])[:, 1], probe.predict_proba(Zs[ok_ho])[:, 1]
        mix = stack([base, s], y, groups)
        rows.append({"bundle": b, "k_types": k, "types": "|".join(types), "n_err": len(err),
                     "n_err_heldout": len(err_ho),
                     "auc_real": roc_auc_score(y, s), "needed_probe": needed(s, y),
                     "needed_base": need_base, "needed_base_plus": needed(mix, y),
                     "gain": need_base - needed(mix, y),
                     "w_label_free": sw(X, Zr),
                     "w_errors": sw(Zs[err], Zr[y == 1]), "w_correct": sw(Zs[ok], Zr[y == 0]),
                     "w_score_label_free": w1(np.r_[s_err, s_ok], s),
                     "w_score_errors": w1(s_err, s[y == 1]), "w_score_correct": w1(s_ok, s[y == 0])})
        if (b + 1) % 10 == 0:
            print(f"묶음 {b + 1}/{a.bundles}")

    df = pd.DataFrame(rows)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "synth_probe.csv", index=False)
    summary = []
    for wcol in ["w_label_free", "w_errors", "w_score_label_free", "w_score_errors"]:
        for m in ["auc_real", "needed_probe", "gain"]:
            rho, p = spearmanr(df[wcol], df[m])
            summary.append({"distance": wcol, "metric": m, "spearman": rho, "p_value": p})
    sm = pd.DataFrame(summary)
    sm.to_csv(out / "synth_probe_summary.csv", index=False)
    print(df[["auc_real", "needed_probe", "gain", "w_label_free", "w_errors", "w_score_label_free",
              "w_score_errors"]].describe().round(3).to_string())
    print("\n거리와 성능의 Spearman 상관\n", sm.round(3).to_string(index=False))
    print(f"\n결과: {out}/")


if __name__ == "__main__":
    main()
