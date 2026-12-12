"""Beyond Compilation (Zhang et al., 2026) 공개 데이터로 바로 해 볼 수 있는 실제 데이터 실험. GPU 필요 없음.

이 데이터에는 GPT-5.2, Gemini-2.5-Pro의 0~10점 채점과 사람 검토 결과가 같이 들어 있다.
대상은 GPT-5.2 agent(config 111)가 만든 Lean 명제 중 컴파일된 198개.
  - 심판 둘 다 9점 이상(채택) 131개 중 70개를 Reviewer 1이 채점
  - 나머지(기각) 67개는 사람 3명이 전부 검토 (Batch A)

하는 일
  1) 층화 추정: 채택/기각 층으로 나눠 198개 전체의 불일치율과 95% 구간을 낸다
  2) 사람 라벨이 있는 137개를 simulate.py가 읽는 형식으로 저장한다 (심판 = GPT-5.2, Gemini)

사용:
  git clone https://github.com/grenadeComing/beyond-compilation
  python run_bc.py --repo beyond-compilation --out data_bc
  python simulate.py --data data_bc/data.jsonl --scores data_bc/scores/*.jsonl --out results_bc --ns 20 40 60 80
"""
import argparse
import csv
import json
from pathlib import Path

from scipy import stats


def cp(x, n):
    lo = stats.beta.ppf(0.025, x, n - x + 1) if x > 0 else 0.0
    hi = stats.beta.ppf(0.975, x + 1, n - x) if x < n else 1.0
    return lo, hi


class BeyondCompilation:
    def __init__(self, repo):
        self.repo = Path(repo)
        self.outputs = {r["id"]: r for r in self._jsonl("outputs/gpt52_agent/config_111.jsonl")}
        self.bench = {r["id"]: r for r in self._jsonl("benchmark/benchmark.jsonl")}
        self.r1 = list(csv.DictReader(open(self.repo / "human_audits/reviewer1_accepted_outputs.csv")))
        self.a = list(csv.DictReader(open(self.repo / "human_audits/batch_A_agent_rejected.csv")))

    def _jsonl(self, rel):
        with open(self.repo / rel, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def compiled(self):
        return [r for r in self.outputs.values() if r["compiles"]]

    def human_labels(self):
        """id -> error(1/0). Reviewer 1은 한 명 점수라 9점 이상을 faithful로 본다 (논문 기준과 같음)."""
        lab = {}
        acc = {r["id"] for r in self.compiled() if r["faithful"]}
        for r in self.r1:
            if r["id"] in acc and r["R1_grade"] not in ("", "nan"):
                lab[r["id"]] = int(float(r["R1_grade"]) < 9)
        for r in self.a:
            if r["human_majority_faithful"] != "":
                lab[r["id"]] = int(r["human_majority_faithful"] == "0")
        return lab

    @staticmethod
    def p_err(grade):
        return None if grade is None or grade < 0 else 1 - grade / 10

    def stratified(self):
        comp = self.compiled()
        lab = self.human_labels()
        acc = [r["id"] for r in comp if r["faithful"]]
        rej = [r["id"] for r in comp if not r["faithful"]]
        acc_lab = [lab[i] for i in acc if i in lab]
        rej_lab = [lab[i] for i in rej if i in lab]
        assert len(rej_lab) == len(rej), "기각 층은 전수 검토여야 한다"
        x, n = sum(acc_lab), len(acc_lab)
        lo, hi = cp(x, n)
        N = len(comp)
        unf_rej = sum(rej_lab)
        point = (unf_rej + len(acc) * x / n) / N
        # 기각 층은 전수라 불확실성이 없다. 채택 층의 비율 구간만 옮긴다
        return {"N": N, "accepted": len(acc), "accepted_audited": n, "accepted_unfaithful": x,
                "rejected": len(rej), "rejected_unfaithful": unf_rej,
                "rate": point, "lo": (unf_rej + len(acc) * lo) / N, "hi": (unf_rej + len(acc) * hi) / N,
                "judge_only_rate": len(rej) / N}

    def export(self, out):
        out = Path(out)
        (out / "scores").mkdir(parents=True, exist_ok=True)
        lab = self.human_labels()
        ids = sorted(lab)
        with open(out / "data.jsonl", "w", encoding="utf-8") as f:
            for i in ids:
                f.write(json.dumps({"id": i, "informal": self.bench[i]["nl_statement"],
                                    "formal": self.outputs[i]["lean_code"], "error": lab[i]},
                                   ensure_ascii=False) + "\n")
        for key, name in [("gpt52_grade", "gpt-5.2"), ("gemini25pro_grade", "gemini-2.5-pro")]:
            with open(out / "scores" / f"{name}.jsonl", "w") as f:
                for i in ids:
                    p = self.p_err(self.outputs[i].get(key))
                    if p is not None:
                        f.write(json.dumps({"id": i, "p_err": p, "judge": name}) + "\n")
        return len(ids), sum(lab.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", default="data_bc")
    a = ap.parse_args()
    bc = BeyondCompilation(a.repo)
    s = bc.stratified()
    print("층화 추정 (GPT-5.2 agent, 컴파일된 명제 전체):")
    for k, v in s.items():
        print(f"  {k}: {v:.4f}" if isinstance(v, float) else f"  {k}: {v}")
    n, e = bc.export(a.out)
    print(f"사람 라벨 {n}개 저장 (오류 {e}개) -> {a.out}/")
    print("주의: 이 라벨 집합은 무작위 표본이 아니다. 기각된 것이 전부 들어가 오류 쪽으로 치우쳐 있다.")


if __name__ == "__main__":
    main()
