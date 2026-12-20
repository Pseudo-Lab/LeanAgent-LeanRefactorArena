"""direct judge 프롬프트를 넣었을 때 모델 내부 표현(hidden state)을 뽑아 저장한다 (GPU, 생성 없음).

합성 오류(FormalRx-Test)와 실제 오류(ProofNetVerif)를 같은 모델, 같은 프롬프트로 통과시켜
  - 합성 오류 중 일부 유형만으로 probe를 학습했을 때 실제 오류에서 얼마나 쓸모 있는지
  - 그 유형들이 실제 오류와 표현 공간에서 얼마나 떨어져 있는지(Wasserstein)
를 CPU에서 비교하는 데 쓴다 (synth_probe.py).

프롬프트는 judge.py의 strict 질문 그대로이고, Qwen3-14B는 "**Answer:" 까지 채운 뒤의 마지막 토큰을 본다.
그 위치가 모델이 Yes/No를 고르기 직전이라 판정에 쓰는 정보가 가장 많이 모여 있을 자리다.
층은 중간, 3/4, 마지막 세 개만 저장한다 (전부 저장하면 너무 크다).

사용:
  python hidden.py --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --prefix "**Answer:" --out hidden/pnv_q14b
  python hidden.py --data data/frx_test.jsonl --model Qwen/Qwen3-14B --load-4bit --prefix "**Answer:" --out hidden/frxtest_q14b
512개씩 part 파일로 저장해서, 끊겨도 같은 명령으로 이어서 돈다.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from data import read_jsonl
from judge import YesNoJudge


class HiddenExtractor(YesNoJudge):
    """output_hidden_states=True는 모든 층의 모든 위치를 들고 있어서, 긴 문장에서 16GB GPU가 가득 차 느려진다.
    필요한 층의 마지막 위치만 hook으로 잡는다. 값은 hidden_states[l]과 같다
    (hidden_states[l] = l번째 decoder 층의 출력, 마지막 hidden_states는 final norm 뒤)."""

    def _modules(self, layers):
        body = self.model.model
        n = len(body.layers)
        return [body.norm if l == n else body.layers[l - 1] for l in layers]

    @torch.no_grad()
    def extract(self, recs, batch_size, layers):
        grabbed = {}

        def hook(k):
            def f(_m, _inp, out):
                h = out[0] if isinstance(out, tuple) else out
                grabbed[k] = h[:, -1, :].float().cpu()  # 왼쪽 padding이라 마지막 위치가 모든 문장의 마지막 토큰
            return f

        handles = [m.register_forward_hook(hook(k)) for k, m in enumerate(self._modules(layers))]
        try:
            out = []
            for i in range(0, len(recs), batch_size):
                chunk = recs[i:i + batch_size]
                enc = self.tok([self._prompt(r, "strict") for r in chunk], return_tensors="pt",
                               padding=True, truncation=True, max_length=self.max_len).to(self.model.device)
                self.model.model(**enc)  # lm_head는 필요 없다
                out.append(torch.stack([grabbed[k] for k in range(len(layers))], 1).numpy().astype(np.float16))
            return np.concatenate(out, 0)
        finally:
            for h in handles:
                h.remove()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--load-4bit", action="store_true")
    ap.add_argument("--prefix", default="")
    ap.add_argument("--out", required=True, help="폴더")
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--part", type=int, default=512)
    a = ap.parse_args()

    recs = read_jsonl(a.data)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ex = HiddenExtractor(a.model, load_4bit=a.load_4bit, prefix=a.prefix)
    n_layers = ex.model.config.num_hidden_layers
    layers = [n_layers // 2, (3 * n_layers) // 4, n_layers]  # hidden_states[0]은 embedding
    (out / "meta.json").write_text(json.dumps({"model": a.model, "prefix": a.prefix, "layers": layers,
                                               "data": a.data, "n": len(recs)}, ensure_ascii=False))
    for k in range(0, len(recs), a.part):
        path = out / f"part{k // a.part:03d}.npz"
        if path.exists():
            continue
        chunk = recs[k:k + a.part]
        h = ex.extract(chunk, a.batch_size, layers)
        np.savez(path, ids=np.array([r["id"] for r in chunk]), h=h)
        print(f"\r저장 {min(k + a.part, len(recs))}/{len(recs)}", end="", flush=True)
    print(f"\n끝: {out} (층 {layers})")


if __name__ == "__main__":
    main()
