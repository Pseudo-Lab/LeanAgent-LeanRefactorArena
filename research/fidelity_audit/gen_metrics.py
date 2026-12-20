"""생성모델 평가 지표로 합성 오류 데이터를 평가하고, 어떤 지표가 audit에서의 쓸모를 예측하는지 본다. GPU 필요 없음.

생성모델 평가에서 Inception 특징 공간에 생성 샘플과 진짜 샘플을 놓고 비교하듯이, 여기서는 Qwen3-14B hidden state
(PCA 64차원)를 특징 공간으로 쓰고 "생성된 것" = 합성 오류 묶음, "진짜" = 실제 ProofNetVerif 명제로 둔다.

지표 (모두 공개 구현)
  FID        : Frechet 거리. pytorch-fid (Seitzer, Apache-2.0)의 calculate_frechet_distance를
               third_party/frechet.py로 옮겨 씀 (패키지 import 시 torchvision이 torch와 충돌하는 환경이 있어서)
  precision  : 합성 샘플이 실제 분포 안에 있는 비율 (현실성)        ┐
  recall     : 실제 샘플이 합성 분포 안에 있는 비율 (다양성)          │ prdc (Naeem et al., ICML 2020,
  density    : precision을 이웃 수로 센 것 (이상치에 덜 민감)         │ clovaai/generative-evaluation-prdc)
  coverage   : 실제 샘플 주변에 합성 샘플이 하나라도 있는 비율         ┘
  vendi      : 합성 묶음 자체의 다양성. Vendi score (Friedman & Dieng, TMLR 2023, MIT)의 score_dual
  rarity     : 합성 샘플이 실제 분포의 드문 곳에 얼마나 놓이는지. Rarity Score (Han et al., ICLR 2023,
               NAVER BSD 라이선스, github.com/hichoe95/Rarity-Score)의 MANIFOLD.rarity. 저장소를 clone해서
               --rarity-src로 src 폴더를 넘긴다
  tail_coverage : coverage를 실제 샘플 중 k-NN 반경이 큰 위 25%(드문 샘플)에서만 잰 것.
               prdc의 compute_nearest_neighbour_distances, compute_pairwise_distance로 계산

두 가지 비교
  label_free : 합성 묶음 전체 vs 실제 전체. 실제 라벨이 필요 없어 audit 전에 계산할 수 있다 (주 분석)
  errors     : 합성 오류 vs 실제 오류. 실제 라벨이 필요하다 (보조 분석)

결과 변수는 synth_probe.py와 같다: 묶음으로 학습한 probe의 실제 AUC, 기존 judge에 더했을 때 1 - rho^2 감소량.
지표가 많으니 Spearman 상관의 p-value를 Holm 방법으로 보정해서 같이 낸다.

사용:
  git clone https://github.com/hichoe95/Rarity-Score
  pip install prdc vendi_score
  python gen_metrics.py --real-hidden hidden/pnv_q14b --syn-hidden hidden/frxtest_q14b \
      --data data/pnv.jsonl --syn data/frx_test.jsonl \
      --base scores/q14b_strict.jsonl scores/q14b_backtrans.jsonl \
      --rarity-src Rarity-Score/src --out results/gen_metrics
"""
import argparse
import contextlib
import io
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from prdc import compute_prdc
from prdc.prdc import compute_nearest_neighbour_distances, compute_pairwise_distance
from scipy.stats import rankdata, spearmanr
from sklearn.metrics import roc_auc_score
from vendi_score import vendi

from data import read_jsonl
from third_party.frechet import calculate_frechet_distance
from synth_probe import SyntheticBundles, load_hidden, needed, stack
from tail_diversity import pca_space, probe


def fid(a, b):
    return float(calculate_frechet_distance(a.mean(0), np.cov(a, rowvar=False), b.mean(0), np.cov(b, rowvar=False)))


def quiet(f, *args, **kw):
    # prdc와 rarity가 매번 print를 해서 막는다
    with contextlib.redirect_stdout(io.StringIO()):
        return f(*args, **kw)


class GenMetrics:
    def __init__(self, real, k, rarity_cls, tail_frac=0.25):
        self.real, self.k = real.astype(np.float32), k
        self.rarity = quiet(rarity_cls, self.real, self.real[:2]) if rarity_cls else None
        r = compute_nearest_neighbour_distances(self.real, k)
        self.real_radius = r
        self.rare = r >= np.quantile(r, 1 - tail_frac)

    def __call__(self, fake):
        fake = fake.astype(np.float32)
        out = quiet(compute_prdc, self.real, fake, self.k)
        d = compute_pairwise_distance(self.real[self.rare], fake)
        out["tail_coverage"] = float((d.min(axis=1) < self.real_radius[self.rare]).mean())
        out["fid"] = fid(fake, self.real)
        if self.rarity is not None:
            scores, ids = quiet(self.rarity.rarity, k=self.k, samples=fake)
            out["rarity"] = float(scores[ids].mean()) if len(ids) else 0.0
            out["in_manifold"] = len(ids) / len(fake)
        return {k: float(v) for k, v in out.items()}


def _stub_torchvision():
    """Rarity-Score의 improved_precision_recall.py는 이미지 특징(VGG)을 뽑으려고 맨 위에서 torchvision을 import한다.
    우리는 특징을 이미 갖고 있어서 거리 계산(compute_pairwise_distances)과 MANIFOLD.rarity만 쓰고, 이 둘은
    torchvision을 안 쓴다. torch와 버전이 맞는 torchvision이 없는 환경에서도 돌도록 빈 모듈을 끼워 둔다."""
    try:
        import torchvision  # noqa: F401
        return
    except Exception:
        pass
    import types
    tv = types.ModuleType("torchvision")
    tv.models = types.ModuleType("torchvision.models")
    tv.transforms = types.ModuleType("torchvision.transforms")
    sys.modules.update({"torchvision": tv, "torchvision.models": tv.models, "torchvision.transforms": tv.transforms})


def holm(p):
    p = np.asarray(p)
    order = np.argsort(p)
    adj = np.empty_like(p)
    run = 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (len(p) - rank) * p[i]))
        adj[i] = run
    return adj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real-hidden", required=True)
    ap.add_argument("--syn-hidden", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--syn", required=True)
    ap.add_argument("--base", nargs="+", required=True)
    ap.add_argument("--rarity-src", default="", help="Rarity-Score 저장소의 src 폴더. 비우면 rarity는 건너뛴다")
    ap.add_argument("--layer", type=int, default=1)
    ap.add_argument("--pca", type=int, default=64)
    ap.add_argument("--k", type=int, default=5, help="prdc와 rarity의 k-NN (prdc 논문 권장 5)")
    ap.add_argument("--bundles", type=int, default=80)
    ap.add_argument("--n-err", type=int, default=300)
    ap.add_argument("--n-ok", type=int, default=300)
    ap.add_argument("--min-count", type=int, default=100)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/gen_metrics")
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)

    rarity_cls = None
    if a.rarity_src:
        sys.path.insert(0, a.rarity_src)
        _stub_torchvision()
        from rarity_score import MANIFOLD
        rarity_cls = MANIFOLD

    r_ids, Hr, _ = load_hidden(a.real_hidden, a.layer)
    s_ids, Hs, _ = load_hidden(a.syn_hidden, a.layer)
    real = {r["id"]: r for r in read_jsonl(a.data)}
    syn = {r["id"]: r for r in read_jsonl(a.syn)}
    y = np.array([real[i]["error"] for i in r_ids], float)
    ys = np.array([syn[i]["error"] for i in s_ids])
    etype = np.array([syn[i].get("error_type") if syn[i]["error"] else None for i in s_ids], dtype=object)
    groups = [real[i]["informal"] for i in r_ids]
    base = np.mean([rankdata(np.array([d[i] for i in r_ids])) / len(r_ids)
                    for d in ({r["id"]: r["p_err"] for r in read_jsonl(p)} for p in a.base)], 0)
    Zr, Zs = pca_space([Hr, Hs], a.pca, a.seed)

    # 실제 쪽 기준 공간은 묶음과 상관없으니 한 번만 만든다
    gm_all = GenMetrics(Zr, a.k, rarity_cls)
    gm_err = GenMetrics(Zr[y == 1], a.k, rarity_cls)
    bundles = SyntheticBundles(etype, np.flatnonzero(ys == 0), a.min_count, rng)
    need_base = needed(stack([base], y, groups), y)

    rows = []
    for b in range(a.bundles):
        k = int(rng.integers(1, min(8, len(bundles.types)) + 1))
        types, err, ok, _, _ = bundles.draw(k, a.n_err, a.n_ok)
        X = np.concatenate([Zs[err], Zs[ok]])
        m = probe(X, np.r_[np.ones(len(err)), np.zeros(len(ok))])
        s = m.predict_proba(Zr)[:, 1]
        row = {"bundle": b, "k_types": k, "types": "|".join(types), "auc_real": roc_auc_score(y, s),
               "gain": need_base - needed(stack([base, s], y, groups), y),
               "vendi": float(vendi.score_dual(Zs[err]))}
        row.update({f"{key}_label_free": v for key, v in gm_all(X).items()})
        row.update({f"{key}_errors": v for key, v in gm_err(Zs[err]).items()})
        rows.append(row)
        if (b + 1) % 10 == 0:
            print(f"묶음 {b + 1}/{a.bundles}", flush=True)

    df = pd.DataFrame(rows)
    metrics = [c for c in df.columns if c.endswith(("_label_free", "_errors"))] + ["vendi", "k_types"]
    summ = []
    for mcol in metrics:
        for target in ["auc_real", "gain"]:
            rho, p = spearmanr(df[mcol], df[target])
            summ.append({"metric": mcol, "target": target, "spearman": rho, "p": p})
    sm = pd.DataFrame(summ)
    sm["p_holm"] = holm(sm["p"].fillna(1).values)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "gen_metrics.csv", index=False)
    sm.to_csv(out / "gen_metrics_summary.csv", index=False)
    print(sm.pivot(index="metric", columns="target", values=["spearman", "p_holm"]).round(3).to_string())
    print(f"\n결과: {out}/")


if __name__ == "__main__":
    main()
