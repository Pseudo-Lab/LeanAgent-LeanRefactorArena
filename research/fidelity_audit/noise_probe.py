"""오류를 올바른 Lean 명제에 더해진 노이즈로 보고 크기를 잰다. GPU 필요 없음.

E1 노이즈 크기
    오류 명제마다, 같은 문제(informal 문장이 같은 것)의 올바른 명제 중 가장 가까운 것과의
    토큰 편집 거리를 잰다. ProofNetVerif는 문제당 후보 10개에 맞는 후보가 섞여 있고,
    FormalRx-Test도 같은 문제의 Aligned 명제가 있으면 같은 방식으로 잴 수 있다.
    d_rel = 편집 거리 / 두 명제 중 긴 쪽 토큰 수 (0이면 같은 명제, 1이면 전부 다름)
    기준선으로 맞는 명제끼리의 거리(ok_ok)도 잰다. 따로 생성된 후보는 맞아도 표현이 달라서,
    오류-맞음 거리가 이 기준선보다 얼마나 큰지를 봐야 한다.
E2 탐지 곡선
    노이즈 크기 4분위 구간마다 judge AUC를 잰다 (그 구간의 오류 vs 그 데이터의 맞는 명제 전체).
    노이즈가 작을수록 AUC가 떨어지면, 미묘한 오류일수록 judge가 못 본다는 뜻이다.

편집 거리는 rapidfuzz (MIT)의 Levenshtein을 토큰 열에 쓴다. pip install rapidfuzz

사용:
  python noise_probe.py \
      --sets pnv=data/pnv.jsonl:scores frx=data/frx_test.jsonl:scores_frx \
      --judges direct14b=q14b_strict.jsonl frx8b=frx8b.jsonl \
      --out results/noise
"""
import argparse
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from rapidfuzz.distance import Levenshtein
from scipy.stats import mannwhitneyu, rankdata

from data import read_jsonl

TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_'.!?]*|\d+|\S")
TAIL = re.compile(r":=\s*(by\b.*|sorry\s*)$", re.S)
NAME = re.compile(r"^\s*(theorem|lemma|example)\s+[^\s:({\[]*")


def tokens(formal):
    # 정리 이름과 증명 자리(:= sorry / := by)는 데이터마다 달라서 비교에서 뺀다
    s = TAIL.sub("", formal.strip())
    s = NAME.sub("theorem X", s)
    return TOKEN.findall(s)


def norm_text(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def auc(y, s):
    r = rankdata(s)
    n1 = y.sum()
    n0 = len(y) - n1
    if n1 == 0 or n0 == 0:
        return np.nan
    return (r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)


class NoiseSet:
    def __init__(self, name, data_path, score_dir, judges):
        self.name = name
        recs = read_jsonl(data_path)
        self.df = pd.DataFrame({"id": [r["id"] for r in recs], "error": [int(r["error"]) for r in recs],
                                "error_type": [r.get("error_type") for r in recs],
                                "problem": [norm_text(r["informal"]) for r in recs]})
        toks = [tokens(r["formal"]) for r in recs]
        self.df["n_tok"] = [len(t) for t in toks]
        self._measure(toks)
        self.scores = {}
        pos = {i: k for k, i in enumerate(self.df["id"])}
        for j, fn in judges.items():
            p = Path(score_dir) / fn
            if not p.exists():
                continue
            s = np.full(len(recs), np.nan)
            for x in read_jsonl(p):
                k = pos.get(x["id"])
                if k is not None and x.get("p_err") is not None:
                    s[k] = x["p_err"]
            if np.mean(~np.isnan(s)) >= 0.95:
                self.scores[j] = s

    def _measure(self, toks):
        by = defaultdict(list)
        for k, (p, e) in enumerate(zip(self.df["problem"], self.df["error"])):
            if e == 0:
                by[p].append(k)
        d_abs = np.full(len(toks), np.nan)
        d_rel = np.full(len(toks), np.nan)
        for k, (p, e) in enumerate(zip(self.df["problem"], self.df["error"])):
            if e != 1 or not by[p]:
                continue
            best = None
            for c in by[p]:
                d = Levenshtein.distance(toks[k], toks[c])
                r = d / max(len(toks[k]), len(toks[c]), 1)
                if best is None or r < best[1]:
                    best = (d, r)
            d_abs[k], d_rel[k] = best
        self.df["d_abs"] = d_abs
        self.df["d_rel"] = d_rel
        # 기준선: 맞는 명제끼리도 쓰는 방식(변수 이름, 표현)이 달라 거리가 생긴다.
        # 오류-맞음 거리에서 이 몫을 빼고 봐야 오류 자체의 크기가 된다
        base = np.full(len(toks), np.nan)
        for p, ks in by.items():
            for k in ks:
                ds = [Levenshtein.distance(toks[k], toks[c]) / max(len(toks[k]), len(toks[c]), 1) for c in ks if c != k]
                if ds:
                    base[k] = min(ds)
        self.df["d_rel_ok_ok"] = base

    def summary(self):
        e = self.df[self.df["error"] == 1]
        m = e["d_rel"].dropna()
        return {"set": self.name, "n_error": len(e), "with_ref": len(m), "d_rel_q25": m.quantile(.25),
                "d_rel_median": m.median(), "d_rel_q75": m.quantile(.75), "d_abs_median": e["d_abs"].median(),
                "ok_ok_n": int(self.df["d_rel_ok_ok"].notna().sum()), "ok_ok_median": self.df["d_rel_ok_ok"].median(),
                "identical_to_ref": int((m == 0).sum())}

    def curve(self, reps, rng):
        df = self.df
        e = df[(df["error"] == 1) & df["d_rel"].notna() & (df["d_rel"] > 0)]
        if len(e) < 20:
            return []
        q = e["d_rel"].quantile([.25, .5, .75]).values
        bins = np.digitize(e["d_rel"].values, q)
        ok = np.flatnonzero(df["error"].values == 0)
        rows = []
        for j, s in self.scores.items():
            for b in range(4):
                idx_e = e.index.values[bins == b]
                y = np.r_[np.ones(len(idx_e)), np.zeros(len(ok))]
                v = np.r_[s[idx_e], s[ok]]
                keep = ~np.isnan(v)
                a = auc(y[keep], v[keep])
                bs = []
                for _ in range(reps):
                    # 오류와 맞는 명제를 따로 복원추출. 문제 단위 묶음은 E1 요약에서만 쓴다
                    ie = rng.choice(idx_e, len(idx_e))
                    io = rng.choice(ok, len(ok))
                    yy = np.r_[np.ones(len(ie)), np.zeros(len(io))]
                    vv = np.r_[s[ie], s[io]]
                    kk = ~np.isnan(vv)
                    bs.append(auc(yy[kk], vv[kk]))
                rows.append({"set": self.name, "judge": j, "bin": b + 1, "n_err": len(idx_e),
                             "d_rel_lo": e["d_rel"].values[bins == b].min(), "d_rel_hi": e["d_rel"].values[bins == b].max(),
                             "auc": a, "lo": np.nanquantile(bs, .025), "hi": np.nanquantile(bs, .975)})
        return rows

    def by_type(self):
        e = self.df[(self.df["error"] == 1) & self.df["error_type"].notna()]
        if e.empty:
            return None
        g = e.groupby("error_type")
        return pd.DataFrame({"set": self.name, "n": g.size(), "with_ref": g["d_rel"].count(),
                             "d_rel_median": g["d_rel"].median()}).sort_values("n", ascending=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="+", required=True, help="이름=데이터:점수폴더")
    ap.add_argument("--judges", nargs="*", default=[], help="이름=점수파일이름")
    ap.add_argument("--reps", type=int, default=500)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/noise")
    a = ap.parse_args()

    judges = dict(x.split("=", 1) for x in a.judges)
    sets = []
    for x in a.sets:
        name, rest = x.split("=", 1)
        d, sd = rest.rsplit(":", 1)
        sets.append(NoiseSet(name, d, sd, judges))
        print(f"[{name}] judge {len(sets[-1].scores)}개")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for s in sets:
        s.df.to_csv(out / f"noise_{s.name}.csv", index=False)

    summ = pd.DataFrame([s.summary() for s in sets])
    summ.to_csv(out / "noise_summary.csv", index=False)
    print("\nE1 노이즈 크기 (같은 문제의 가장 가까운 맞는 명제와의 거리)")
    print(summ.round(3).to_string(index=False))
    if len(sets) >= 2:
        a0, a1 = (s.df.loc[s.df["error"] == 1, "d_rel"].dropna() for s in sets[:2])
        if len(a0) and len(a1):
            p = mannwhitneyu(a0, a1).pvalue
            print(f"{sets[0].name} vs {sets[1].name} Mann-Whitney p = {p:.3g}")

    types = [t for t in (s.by_type() for s in sets) if t is not None]
    if types:
        tt = pd.concat(types)
        tt.to_csv(out / "noise_by_type.csv")
        print("\n유형별 노이즈 크기")
        print(tt.round(3).to_string())

    rng = np.random.default_rng(a.seed)
    rows = [r for s in sets for r in s.curve(a.reps, rng)]
    if rows:
        cv = pd.DataFrame(rows)
        cv.to_csv(out / "detect_curve.csv", index=False)
        print("\nE2 노이즈 크기 구간별 AUC (1구간 = 가장 미묘한 오류)")
        print(cv.pivot_table(index=["set", "judge"], columns="bin", values="auc").round(3).to_string())
    print("\n저장:", out)


if __name__ == "__main__":
    main()
