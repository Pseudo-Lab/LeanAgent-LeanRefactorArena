"""run_robust.sh 결과(layer x seed)를 한 표로 모은다.

gen_metrics: 지표마다 실행 몇 번 중 몇 번이 Holm 유의였는지, 부호가 몇 번 같았는지
e1        : 빈도 vs balanced 이득 Spearman이 실행마다 어땠는지
"""
import argparse
from pathlib import Path

import pandas as pd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="results/robust")
    a = ap.parse_args()
    root = Path(a.root)

    gm, e1 = [], []
    for d in sorted(root.glob("L*_s*")):
        L, s = d.name[1:].split("_s")
        f = d / "gen_metrics_summary.csv"
        if f.exists():
            gm.append(pd.read_csv(f).assign(layer=int(L), seed=int(s)))
        f = d / "e1_summary.csv"
        if f.exists():
            e1.append(pd.read_csv(f).assign(layer=int(L), seed=int(s)))

    if gm:
        df = pd.concat(gm)
        df.to_csv(root / "gen_metrics_all.csv", index=False)
        g = df.groupby(["target", "metric"])
        tab = pd.DataFrame({
            "runs": g.size(),
            "rho_median": g["spearman"].median(),
            "rho_min": g["spearman"].min(),
            "rho_max": g["spearman"].max(),
            "holm_sig": g["p_holm"].apply(lambda p: int((p < 0.05).sum())),
            "same_sign": g["spearman"].apply(lambda r: int(max((r > 0).sum(), (r < 0).sum()))),
        })
        tab.to_csv(root / "gen_metrics_robust.csv")
        print("gen_metrics: layer 3개 x seed 3개")
        print(tab.round(3).to_string())

    if e1:
        df = pd.concat(e1)
        df.to_csv(root / "e1_all.csv", index=False)
        print("\ne1: 실행별 Spearman")
        print(df.pivot_table(index=["layer", "seed"], columns="what", values="spearman").round(3).to_string())


if __name__ == "__main__":
    main()
