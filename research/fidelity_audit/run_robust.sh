#!/bin/bash
# 주장 2(diversity가 쓸모를 예측, 분포 일치 지표는 못 함)와 주장 4(드문 유형일수록 탐지가 약함)가
# layer 하나, seed 하나에서만 나온 것인지 본다. 이미 뽑아 둔 hidden state만 쓰므로 GPU가 필요 없다.
# run_cc.sh가 GPU를 쓰는 동안 같이 돌려도 된다.
#   nohup bash run_robust.sh > run_robust.log 2>&1 &
set -u
PY=~/venvs/rq2/bin/python
# 예전에 clone한 Rarity-Score 위치. 다르면 RAR=경로 bash run_robust.sh
RAR=${RAR:-Rarity-Score/src}
[ -d "$RAR" ] || { echo "Rarity-Score/src 없음: rarity는 건너뜀"; RAR=""; }

for L in 0 1 2; do          # hidden.py layer [20, 30, 40]
  for S in 0 1 2; do
    o=results/robust/L${L}_s${S}
    [ -f $o/gen_metrics_summary.csv ] || $PY gen_metrics.py --real-hidden hidden/pnv_q14b --syn-hidden hidden/frxtest_q14b \
        --data data/pnv.jsonl --syn data/frx_test.jsonl \
        --base scores/q14b_strict.jsonl scores/q14b_backtrans.jsonl \
        --rarity-src "$RAR" --layer $L --seed $S --out $o
    [ -f $o/e1_summary.csv ] || $PY tail_diversity.py e1 --syn-hidden hidden/frxtest_q14b --syn data/frx_test.jsonl \
        --layer $L --seed $S --out $o
  done
done
$PY robust_summary.py --root results/robust
echo "끝"
