"""GPU 없이 파이프라인을 시험하려고 만든 가짜 데이터. 실제 실험에는 쓰지 않는다."""
import argparse
import json
from pathlib import Path

import numpy as np


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3000)
    ap.add_argument("--theta", type=float, default=0.3)
    ap.add_argument("--judges", type=int, default=3)
    ap.add_argument("--out", default="synthetic")
    a = ap.parse_args()
    rng = np.random.default_rng(1)
    out = Path(a.out)
    (out / "scores").mkdir(parents=True, exist_ok=True)
    Y = (rng.random(a.n) < a.theta).astype(int)
    hard = rng.normal(0, 1, a.n)  # 모든 심판이 같이 헷갈리는 정도. 심판끼리 독립이 아니게 만든다
    with open(out / "data.jsonl", "w") as f:
        for i, y in enumerate(Y):
            f.write(json.dumps({"id": str(i), "informal": "", "formal": "", "error": int(y)}) + "\n")
    for j in range(a.judges):
        skill = 1.0 + 0.4 * j
        logit = skill * (2 * Y - 1) - 0.8 * hard * (2 * Y - 1) + rng.normal(0, 1, a.n) + 0.5  # +0.5: 오류 쪽으로 치우친 심판
        p = 1 / (1 + np.exp(-logit))
        with open(out / "scores" / f"judge{j}.jsonl", "w") as f:
            for i, v in enumerate(p):
                f.write(json.dumps({"id": str(i), "p_err": float(v), "judge": f"synthetic{j}"}) + "\n")
    print("theta", Y.mean())


if __name__ == "__main__":
    main()
