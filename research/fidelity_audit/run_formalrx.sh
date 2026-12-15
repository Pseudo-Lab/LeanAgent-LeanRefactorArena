#!/bin/bash
# FormalRx 1.7B/4B/8B를 실제 오류(ProofNetVerif)와 합성 오류(FormalRx-Test)에 모두 돌린다.
# 나가 있는 동안 돌리는 용도. 끊기면 같은 명령으로 다시 실행하면 된 것은 건너뛴다.
#   nohup bash run_formalrx.sh > run_formalrx.log 2>&1 &
# GPU 메모리가 모자라면 EXTRA="--load-4bit" bash run_formalrx.sh
set -u
PY=~/venvs/rq2/bin/python
EXTRA=${EXTRA:-}

[ -f data/frx_test.jsonl ] || $PY formalrx_judge.py prep-test --out data/frx_test.jsonl

for m in 8b 4b 1.7B; do
  echo "=== FormalRx-$m : ProofNetVerif ==="
  $PY formalrx_judge.py --data data/pnv.jsonl --model LARK-Lab/FormalRx-$m $EXTRA --out scores/frx${m}.jsonl
  echo "=== FormalRx-$m : FormalRx-Test ==="
  $PY formalrx_judge.py --data data/frx_test.jsonl --model LARK-Lab/FormalRx-$m $EXTRA --out scores/frx${m}_on_frxtest.jsonl
done
echo "끝"
