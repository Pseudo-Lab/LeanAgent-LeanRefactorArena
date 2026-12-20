"""합성 오류로 학습한 judge가 드문 오류 유형(꼬리)을 놓치는지, 그리고 오류 유형 다양성이 신뢰구간 폭을
얼마나 바꾸는지 본다. GPU 필요 없음 (hidden.py가 뽑은 hidden state 사용).

e1  드문 유형을 버리는가
    FormalRx-Test 오류 유형 28개는 빈도가 7~736개로 꼬리가 길다. 합성 데이터를 유형별로 반씩 나눠
    한쪽으로 probe를 학습하고 다른 쪽에서 유형별 AUC(그 유형 오류 vs 합성의 맞는 명제)를 잰다.
    빈도 효과와 유형 자체의 난이도를 떼어 보려고 같은 크기로 두 번 학습한다.
      natural  : 원래 빈도 비율대로 뽑음 (흔한 유형이 많이 들어감)
      balanced : 유형마다 같은 수를 뽑음
    balanced로 바꿨을 때 드문 유형의 AUC가 더 많이 오르면, natural에서 드문 유형을 덜 배운 원인이 빈도다.

ci  오류 유형 다양성과 신뢰구간 폭
    synth_probe.py와 같은 합성 묶음(유형 1~8개)마다 probe를 judge로 써서, 실제 ProofNetVerif에서
    human label n개로 PPI++ 95% 구간을 반복해 만든다. 유형 수에 따라 구간 폭과 coverage가 어떻게 변하는지 본다.
    PPI++는 judge가 나빠도 coverage가 보장되니 다양성은 구간 폭(효율)으로만 드러나야 한다.
    PPI++ 구간은 공식 구현 ppi_py (Angelopoulos et al., MIT; pip install ppi_python)의 ppi_mean_ci와
    classical_mean_ci로 만든다. ppi_py는 i.i.d.(무한 모집단)를 가정해서 유한 모집단 보정(FPC)이 없다.
    n = 100, N = 3,752면 보정 계수가 0.97이라 구간이 1~2% 넓게(보수적으로) 나온다.

사용:
  python tail_diversity.py e1 --syn-hidden hidden/frxtest_q14b --syn data/frx_test.jsonl --out results/tail
  python tail_diversity.py ci --real-hidden hidden/pnv_q14b --syn-hidden hidden/frxtest_q14b \
      --data data/pnv.jsonl --syn data/frx_test.jsonl --out results/tail
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.decomposition import PCA
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

from data import read_jsonl
import ppi_py
from synth_probe import SyntheticBundles, load_hidden


def pca_space(blocks, k, seed):
    """여러 데이터의 hidden state를 합쳐 표준화와 PCA. 라벨은 안 쓴다."""
    allh = np.concatenate(blocks, 0)
    mu, sd = allh.mean(0), allh.std(0) + 1e-6
    pca = PCA(k, random_state=seed).fit((allh - mu) / sd)
    return [pca.transform((b - mu) / sd) for b in blocks]


def probe(X, t):
    return LogisticRegression(max_iter=2000, C=0.1).fit(X, t)


class TailExperiment:
    def __init__(self, Z, etype, ys, rng):
        self.Z, self.etype, self.ys, self.rng = Z, etype, ys, rng
        self.types = sorted({t for t in etype if t is not None})

    def split(self):
        """유형마다 반씩 train/test. 맞는 명제도 반씩."""
        tr, te = {}, {}
        for t in self.types + [None]:
            idx = self.rng.permutation(np.flatnonzero(self.etype == t) if t else np.flatnonzero(self.ys == 0))
            h = len(idx) // 2
            tr[t], te[t] = idx[:h], idx[h:]
        return tr, te

    def train_set(self, tr, scheme, per_type):
        n_total = per_type * len(self.types)
        if scheme == "balanced":
            err = np.concatenate([self.rng.choice(tr[t], min(per_type, len(tr[t])), replace=False) for t in self.types])
        else:
            pool = np.concatenate([tr[t] for t in self.types])
            err = self.rng.choice(pool, min(n_total, len(pool)), replace=False)
        ok = self.rng.choice(tr[None], min(len(err), len(tr[None])), replace=False)
        return err, ok

    def run(self, reps, per_type, min_test):
        freq = {t: int((self.etype == t).sum()) for t in self.types}
        rows = []
        for r in range(reps):
            tr, te = self.split()
            for scheme in ["natural", "balanced"]:
                err, ok = self.train_set(tr, scheme, per_type)
                m = probe(np.concatenate([self.Z[err], self.Z[ok]]), np.r_[np.ones(len(err)), np.zeros(len(ok))])
                s_ok = m.predict_proba(self.Z[te[None]])[:, 1]
                for t in self.types:
                    if len(te[t]) < min_test:
                        continue
                    s_t = m.predict_proba(self.Z[te[t]])[:, 1]
                    auc = roc_auc_score(np.r_[np.ones(len(s_t)), np.zeros(len(s_ok))], np.r_[s_t, s_ok])
                    rows.append({"rep": r, "scheme": scheme, "type": t, "freq": freq[t],
                                 "n_train_type": int(np.isin(err, tr[t]).sum()), "auc": auc})
        return pd.DataFrame(rows)


def cmd_e1(a):
    rng = np.random.default_rng(a.seed)
    s_ids, Hs, meta = load_hidden(a.syn_hidden, a.layer)
    syn = {r["id"]: r for r in read_jsonl(a.syn)}
    ys = np.array([syn[i]["error"] for i in s_ids])
    etype = np.array([syn[i].get("error_type") if syn[i]["error"] else None for i in s_ids], dtype=object)
    (Z,) = pca_space([Hs], a.pca, a.seed)
    df = TailExperiment(Z, etype, ys, rng).run(a.reps, a.per_type, a.min_test)

    per = df.groupby(["type", "scheme"]).agg(freq=("freq", "first"), auc=("auc", "mean"),
                                             n_train=("n_train_type", "mean")).unstack("scheme")
    per.columns = [f"{x}_{y}" for x, y in per.columns]
    per = per.rename(columns={"freq_natural": "freq"}).drop(columns=["freq_balanced"])
    per["gain_balanced"] = per["auc_balanced"] - per["auc_natural"]
    per = per.sort_values("freq")
    tail = per["freq"] <= per["freq"].median()
    summary = pd.DataFrame([
        {"what": "natural: 빈도 vs AUC", "spearman": spearmanr(per["freq"], per["auc_natural"])[0],
         "p": spearmanr(per["freq"], per["auc_natural"])[1]},
        {"what": "balanced: 빈도 vs AUC", "spearman": spearmanr(per["freq"], per["auc_balanced"])[0],
         "p": spearmanr(per["freq"], per["auc_balanced"])[1]},
        {"what": "빈도 vs balanced 이득", "spearman": spearmanr(per["freq"], per["gain_balanced"])[0],
         "p": spearmanr(per["freq"], per["gain_balanced"])[1]},
    ])
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    per.to_csv(out / "e1_per_type.csv")
    summary.to_csv(out / "e1_summary.csv", index=False)
    print(per.round(3).to_string())
    print(f"\n꼬리(빈도 중앙값 이하 {tail.sum()}개 유형) 평균 AUC: natural {per.loc[tail, 'auc_natural'].mean():.3f}, "
          f"balanced {per.loc[tail, 'auc_balanced'].mean():.3f}")
    print(f"머리({(~tail).sum()}개 유형) 평균 AUC: natural {per.loc[~tail, 'auc_natural'].mean():.3f}, "
          f"balanced {per.loc[~tail, 'auc_balanced'].mean():.3f}")
    print("\n", summary.round(3).to_string(index=False))


def cmd_ci(a):
    rng = np.random.default_rng(a.seed)
    r_ids, Hr, _ = load_hidden(a.real_hidden, a.layer)
    s_ids, Hs, _ = load_hidden(a.syn_hidden, a.layer)
    real = {r["id"]: r for r in read_jsonl(a.data)}
    syn = {r["id"]: r for r in read_jsonl(a.syn)}
    y = np.array([real[i]["error"] for i in r_ids], float)
    ys = np.array([syn[i]["error"] for i in s_ids])
    etype = np.array([syn[i].get("error_type") if syn[i]["error"] else None for i in s_ids], dtype=object)
    Zr, Zs = pca_space([Hr, Hs], a.pca, a.seed)
    bundles = SyntheticBundles(etype, np.flatnonzero(ys == 0), a.min_count, rng)
    theta, N = y.mean(), len(y)

    def draws():
        return [rng.choice(N, a.n, replace=False) for _ in range(a.reps)]

    def unlabeled(lab):
        return np.setdiff1d(np.arange(N), lab)

    # classical 구간 폭은 judge와 무관해서 한 번만 잰다
    cls = [ppi_py.classical_mean_ci(y[lab], alpha=0.05) for lab in draws()]
    cls_width = np.mean([hi - lo for lo, hi in cls])
    rows = []
    for b in range(a.bundles):
        k = int(rng.integers(1, min(8, len(bundles.types)) + 1))
        types, err, ok, _, _ = bundles.draw(k, a.n_err, a.n_ok)
        m = probe(np.concatenate([Zs[err], Zs[ok]]), np.r_[np.ones(len(err)), np.zeros(len(ok))])
        f = m.predict_proba(Zr)[:, 1]
        cis = []
        for lab in draws():
            lo, hi = ppi_py.ppi_mean_ci(y[lab], f[lab], f[unlabeled(lab)], alpha=0.05)
            cis.append((float(np.ravel(lo)[0]), float(np.ravel(hi)[0])))
        width = np.mean([hi - lo for lo, hi in cis])
        rows.append({"bundle": b, "k_types": k, "types": "|".join(types), "auc_real": roc_auc_score(y, f),
                     "width": width, "coverage": np.mean([lo <= theta <= hi for lo, hi in cis]),
                     "width_vs_classical": width / cls_width})
        if (b + 1) % 20 == 0:
            print(f"묶음 {b + 1}/{a.bundles}")
    df = pd.DataFrame(rows)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "ci_bundles.csv", index=False)
    by_k = df.groupby("k_types")[["auc_real", "width", "width_vs_classical", "coverage"]].mean()
    by_k["bundles"] = df.groupby("k_types").size()
    by_k.to_csv(out / "ci_by_k.csv")
    rho, p = spearmanr(df["k_types"], df["width"])
    print(f"classical 구간 폭 (n={a.n}): {cls_width:.4f}")
    print(by_k.round(4).to_string())
    print(f"\n유형 수 vs 구간 폭 Spearman {rho:.3f} (p={p:.3g}), 전체 coverage {df['coverage'].mean():.3f} "
          f"(최저 {df['coverage'].min():.3f})")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e1 = sub.add_parser("e1")
    e1.add_argument("--syn-hidden", required=True)
    e1.add_argument("--syn", required=True)
    e1.add_argument("--per-type", type=int, default=40, help="balanced에서 유형당 학습 수. natural도 총수를 맞춘다")
    e1.add_argument("--min-test", type=int, default=5, help="test 쪽 예시가 이보다 적은 유형은 AUC를 안 잰다")
    e1.add_argument("--reps", type=int, default=20)
    ci = sub.add_parser("ci")
    ci.add_argument("--real-hidden", required=True)
    ci.add_argument("--syn-hidden", required=True)
    ci.add_argument("--data", required=True)
    ci.add_argument("--syn", required=True)
    ci.add_argument("--n", type=int, default=100)
    ci.add_argument("--bundles", type=int, default=80)
    ci.add_argument("--n-err", type=int, default=300)
    ci.add_argument("--n-ok", type=int, default=300)
    ci.add_argument("--min-count", type=int, default=100)
    ci.add_argument("--reps", type=int, default=500)
    for p in (e1, ci):
        p.add_argument("--layer", type=int, default=1)
        p.add_argument("--pca", type=int, default=64)
        p.add_argument("--seed", type=int, default=0)
        p.add_argument("--out", default="results/tail")
    a = ap.parse_args()
    {"e1": cmd_e1, "ci": cmd_ci}[a.cmd](a)


if __name__ == "__main__":
    main()
