#!/bin/bash
# 주장 1(합성 벤치마크 순위 != 실제 순위) 검증용 judge 점수.
#   실제 1: ProofNetVerif (scores/, 이미 있는 것은 건너뜀)
#   실제 2: ConsistencyCheck (scores_cc/)
#   합성  : FormalRx-Test 1000개 표본 (scores_frx/)
# 같은 judge 설정을 세 데이터에 똑같이 돌린다. 점수 파일 이름도 세 폴더에서 같게 둔다.
# 끊기면 같은 명령으로 다시 실행. 된 것은 건너뛴다.
#   nohup bash run_cc.sh > run_cc.log 2>&1 &
# Llama는 gated라 HF에서 라이선스 동의 + huggingface-cli login 먼저. 안 되면 그 단계만 실패하고 넘어간다.
set -u
PY=~/venvs/rq2/bin/python
Q4=--load-4bit

[ -f data/cc.jsonl ] || $PY data_cc.py cc --pnv data/pnv.jsonl --out data/cc.jsonl
[ -f data/frx_s1000.jsonl ] || $PY data_cc.py frx --syn data/frx_test.jsonl --n 1000 --out data/frx_s1000.jsonl
# judge.py는 끝날 때 한 번에 저장하므로 파일이 있으면 끝난 것
yn() { local out=${@: -1}; [ -f "$out" ] && { echo "있음: $out"; return; }; $PY judge.py "${@:1:$#-2}" --out "$out"; }
mkdir -p scores_cc scores_frx back_cc back_frx pmi_cc pmi_frx pmi_fam

# FormalRx는 7030개 전부 이미 돌렸으니 합성 표본은 그 파일을 그대로 쓴다 (id로 맞춤)
for m in 8b 4b 1.7B; do
  [ -e scores_frx/frx$m.jsonl ] || ln -s ../scores/frx${m}_on_frxtest.jsonl scores_frx/frx$m.jsonl
done

# (이름 데이터 점수폴더)
SETS="cc:data/cc.jsonl:scores_cc frx:data/frx_s1000.jsonl:scores_frx"

echo "=== 1. direct judge (Qwen3 4B/8B/14B) ==="
for s in $SETS; do
  IFS=: read n d o <<< "$s"
  yn --data $d --model Qwen/Qwen3-4B --variant strict --out $o/Qwen3-4B_strict.jsonl
  yn --data $d --model Qwen/Qwen3-8B $Q4 --variant strict --out $o/q8b_strict.jsonl
  yn --data $d --model Qwen/Qwen3-14B $Q4 --variant strict --prefix "**Answer:" --out $o/q14b_strict.jsonl
done

echo "=== 2. FormalRx (ConsistencyCheck만) ==="
for m in 8b 4b 1.7B; do
  $PY formalrx_judge.py --data data/cc.jsonl --model LARK-Lab/FormalRx-$m $Q4 --out scores_cc/frx$m.jsonl
done

echo "=== 3. PMI / FormalAlign (Qwen3-14B) ==="
for s in $SETS; do
  IFS=: read n d o <<< "$s"
  [ -f $o/q14b_pmi_lean.jsonl ] || $PY pmi.py score --data $d --model Qwen/Qwen3-14B $Q4 --out pmi_$n/q14b.jsonl --tag q14b --outdir $o
done

echo "=== 4. 다른 모델 계열: direct + PMI (Phi-4, Llama-3.1-8B), 세 데이터 모두 ==="
ALL="pnv:data/pnv.jsonl:scores $SETS"
for fam in phi4:microsoft/phi-4 llama8b:meta-llama/Llama-3.1-8B-Instruct; do
  IFS=: read tag model <<< "$fam"
  for s in $ALL; do
    IFS=: read n d o <<< "$s"
    yn --data $d --model $model $Q4 --variant strict --out $o/${tag}_strict.jsonl
    [ -f $o/${tag}_pmi_lean.jsonl ] || $PY pmi.py score --data $d --model $model $Q4 --out pmi_fam/${tag}_$n.jsonl --tag $tag --outdir $o
  done
done

echo "=== 5. BC judge (Qwen3-14B, 생성 있음) ==="
for s in $SETS; do
  IFS=: read n d o <<< "$s"
  $PY bc_judge.py --data $d --model Qwen/Qwen3-14B $Q4 --out $o/q14b_bcjudge.jsonl
done

echo "=== 6. 역번역 (Qwen3-14B, 생성이 가장 김) ==="
for s in $SETS; do
  IFS=: read n d o <<< "$s"
  $PY crosscheck.py informalize --data $d --model Qwen/Qwen3-14B $Q4 --out back_$n/q14b.jsonl
  $PY crosscheck.py compare --data $d --back back_$n/q14b.jsonl --model Qwen/Qwen3-14B $Q4 --out $o/q14b_backtrans.jsonl
done
echo "끝"
