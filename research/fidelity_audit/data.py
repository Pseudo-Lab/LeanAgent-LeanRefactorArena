"""데이터를 하나의 형식(jsonl)으로 맞춘다.

한 줄 = {"id", "informal", "formal", "error"}
error는 사람 라벨이다. 1이면 Lean 명제가 원래 문제와 뜻이 다르다.

사용:
  python data.py proofnetverif --out data/pnv.jsonl
  python data.py proofnetverif --parquet path/to/valid.parquet --out data/pnv.jsonl
"""
import argparse
import json
import sys
from pathlib import Path


class Record:
    def __init__(self, rid, informal, formal, error, extra=None):
        self.rid = str(rid)
        self.informal = informal
        self.formal = formal
        self.error = int(error)
        self.extra = extra or {}

    def to_dict(self):
        d = {"id": self.rid, "informal": self.informal, "formal": self.formal, "error": self.error}
        d.update(self.extra)
        return d


def write_jsonl(records, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r.to_dict(), ensure_ascii=False) + "\n")


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class ProofNetVerif:
    """Poiroux et al. (EMNLP 2025)의 ProofNetVerif. 사람이 faithful 여부를 라벨링한 3,752쌍.

    컬럼 이름은 카드에서 확인하지 못해서 후보 목록으로 찾는다.
    못 찾으면 컬럼 목록을 보여 주고 멈추니 --cols로 직접 지정할 것.
    """

    ID = ["id", "uid", "name"]
    INFORMAL = ["nl_statement", "informal_statement", "informal", "natural_language"]
    FORMAL = ["lean4_prediction", "prediction", "formal_statement", "lean4_formalization", "formal"]
    LABEL = ["correct", "label", "is_correct", "faithful"]

    def __init__(self, parquet=None, cols=None):
        self.parquet = parquet
        self.cols = cols or {}

    def _frames(self):
        import pandas as pd
        if self.parquet:
            return [pd.read_parquet(p) for p in self.parquet]
        from datasets import load_dataset
        ds = load_dataset("PAug/ProofNetVerif")
        out = []
        for split, part in ds.items():
            df = part.to_pandas()
            df["_split"] = split
            out.append(df)
        return out

    @staticmethod
    def _pick(columns, candidates, key, forced):
        if key in forced:
            return forced[key]
        for c in candidates:
            if c in columns:
                return c
        return None

    def load(self):
        import pandas as pd
        df = pd.concat(self._frames(), ignore_index=True)
        cols = list(df.columns)
        pick = {k: self._pick(cols, cand, k, self.cols)
                for k, cand in [("id", self.ID), ("informal", self.INFORMAL),
                                ("formal", self.FORMAL), ("label", self.LABEL)]}
        missing = [k for k, v in pick.items() if v is None and k != "id"]
        if missing:
            sys.exit(f"컬럼을 못 찾음: {missing}\n있는 컬럼: {cols}\n"
                     f"예: --cols informal=nl_statement formal=lean4_prediction label=correct")
        print("사용한 컬럼:", pick)
        recs = []
        for i, row in df.iterrows():
            rid = row[pick["id"]] if pick["id"] else i
            if "_split" in df.columns:
                rid = f"{row['_split']}-{rid}-{i}"
            faithful = bool(row[pick["label"]])
            recs.append(Record(rid, row[pick["informal"]], row[pick["formal"]], error=not faithful))
        return recs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", choices=["proofnetverif"])
    ap.add_argument("--parquet", nargs="*", help="이미 받아 둔 parquet 파일들")
    ap.add_argument("--cols", nargs="*", default=[], help="key=column 형식")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    cols = dict(kv.split("=", 1) for kv in a.cols)
    recs = ProofNetVerif(a.parquet, cols).load()
    write_jsonl(recs, a.out)
    n_err = sum(r.error for r in recs)
    print(f"{len(recs)}개 저장, 오류 {n_err}개 ({n_err / len(recs):.1%}) -> {a.out}")


if __name__ == "__main__":
    main()
