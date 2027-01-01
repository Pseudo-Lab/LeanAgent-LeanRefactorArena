#!/usr/bin/env bash
# WSL에서: source ~/venvs/rq2/bin/activate && bash run_all.sh
set -e
mkdir -p data scores results back

# 1) 사람 라벨 데이터 (ProofNetVerif) 받기
[ -f data/pnv.jsonl ] || python data.py proofnetverif --out data/pnv.jsonl

# 2) 로컬 심판. 모델 x 프롬프트 조합마다 파일 하나 = 검토자 하나
for model in Qwen/Qwen2.5-3B-Instruct Qwen/Qwen3-4B; do
  for v in plain strict; do
    name=$(basename $model)_$v
    [ -f scores/$name.jsonl ] || python judge.py --data data/pnv.jsonl --model $model --variant $v --out scores/$name.jsonl --batch-size 8
  done
done

# 2-1) 역번역 교차검증
# 끊겨도 같은 명령으로 이어서 돈다
python crosscheck.py informalize --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out back/q14b.jsonl
python crosscheck.py compare --data data/pnv.jsonl --back back/q14b.jsonl --model Qwen/Qwen3-14B --load-4bit --out scores/q14b_backtrans.jsonl

# 3) 추정기 비교
python simulate.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/pnv
python conformal.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/pnv_conformal

# 4) Beyond Compilation 실제 데이터 (GPU 필요 없음)
[ -d beyond-compilation ] || git clone --depth 1 https://github.com/grenadeComing/beyond-compilation
python run_bc.py --repo beyond-compilation --out data_bc
python simulate.py --data data_bc/data.jsonl --scores data_bc/scores/*.jsonl --out results/bc --ns 20 40 60
