# fidelity_audit

작성: 박채원 (개인 연구)

Lean 벤치마크의 **명제 오류율**(Lean 명제가 원래 문제와 뜻이 다른 비율)을, 사람 라벨은 조금만 쓰고 LLM 심판 점수를 같이 써서 **유효한 95% 신뢰구간**으로 추정하는 실험 코드.

## 파일

| 파일 | 하는 일 | GPU |
|---|---|---|
| `data.py` | ProofNetVerif(사람 라벨 3,752쌍)를 `data/pnv.jsonl`로 변환 | 아니오 |
| `judge.py` | 로컬 LLM이 명제마다 오류 확률을 매김 (Yes/No 다음 토큰 확률, 생성 없음) | 예 |
| `estimators.py` | 추정기: 기준선(judge-only, classical) + PPI, PPI++, active PPI, Lean 인증 층 PPI | 아니오 |
| `crosscheck.py` | 역번역 교차검증: Lean 명제를 자연어로 되옮겨 원문과 같은 주장인지 Yes/No 확률 | 예 |
| `conformal.py` | 명제별 판정(conformal selection + BH, FDR 보장)과 여러 심판을 합친 cross-fit PPI | 아니오 |
| `curve.py` | 심판별로 AUC, 사람 라벨 절약 배수(실측과 이론값), conformal 판정의 FDR·power를 정리 | 아니오 |
| `simulate.py` | 라벨 일부만 있는 척 반복 → coverage, 구간 폭, bias 비교 | 아니오 |
| `run_bc.py` | Beyond Compilation 공개 데이터(GPT-5.2·Gemini 채점 + 사람 검토)로 실제 데이터 실험 | 아니오 |
| `make_synthetic.py` | 파이프라인 점검용 가짜 데이터 | 아니오 |
| `run_all.sh` | 위 순서를 한 번에 | |

## 설치 (GPU 데스크탑 WSL)

```bash
source ~/venvs/rq2/bin/activate          # torch 2.11+cu128 이미 깔린 환경
pip install -r requirements.txt
python -c "import torch; print(torch.cuda.get_device_name(0))"   # RTX 5080 나오면 OK
```

torch를 새로 깔아야 하면 cu128 빌드로 깔 것 (cu121은 5080에서 "no kernel image" 오류).

## 실행 순서

```bash
# 0) 가짜 데이터로 먼저 돌아가는지 확인 (1분)
python make_synthetic.py --out syn
python simulate.py --data syn/data.jsonl --scores syn/scores/*.jsonl --out syn/res --reps 100

# 1) 데이터
python data.py proofnetverif --out data/pnv.jsonl
#   컬럼을 못 찾는다고 나오면 화면에 나온 컬럼 목록을 보고:
#   python data.py proofnetverif --out data/pnv.jsonl --cols informal=<열> formal=<열> label=<열>

# 2) 심판 (먼저 --limit 50으로 시험)
python judge.py --data data/pnv.jsonl --model Qwen/Qwen2.5-3B-Instruct --variant plain --out scores/q3b_plain.jsonl --limit 50
python judge.py --data data/pnv.jsonl --model Qwen/Qwen2.5-3B-Instruct --variant plain --out scores/q3b_plain.jsonl
python judge.py --data data/pnv.jsonl --model Qwen/Qwen2.5-3B-Instruct --variant strict --out scores/q3b_strict.jsonl
python judge.py --data data/pnv.jsonl --model Qwen/Qwen3-4B --variant plain --out scores/q4b_plain.jsonl
python judge.py --data data/pnv.jsonl --model Qwen/Qwen3-4B --variant strict --out scores/q4b_strict.jsonl

# 2-1) 역번역 교차검증 (생성이 들어가 judge.py보다 느리다)
python crosscheck.py --data data/pnv.jsonl --model Qwen/Qwen2.5-3B-Instruct --out scores/q3b_backtrans.jsonl --limit 20
python crosscheck.py --data data/pnv.jsonl --model Qwen/Qwen2.5-3B-Instruct --out scores/q3b_backtrans.jsonl

# 3) 비교
python simulate.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/pnv
python conformal.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/pnv_conformal
python curve.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/curve --alpha 0.1
python curve.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/curve_a02 --alpha 0.2
```

Qwen3-14B는 Yes/No 대신 `**Answer:`부터 쓰므로 `--prefix "**Answer:"`를 붙인다.

7B~8B 모델은 bf16이면 16GB에 빠듯하다. `--load-4bit`를 붙이거나 3B~4B 모델부터 쓴다.
bitsandbytes가 5080에서 안 되면 4bit 없이 3B~4B 모델만 쓰면 된다.

`judge.py`가 끝날 때 "Yes/No 확률 합이 0.5 미만인 항목"이 많다고 나오면, 그 모델이 Yes/No로 바로 답하지 않는 것이니 다른 모델을 쓴다.

## 결과 파일 (`results/pnv/`)

- `judges.csv`: 심판별 AUC, precision, recall, 심판만 믿었을 때의 오류율
- `ppi_grid.csv`, `ppi_grid.png`: 사람 라벨 수(n)별 방법 비교. 같은 n에서 coverage가 0.95 근처이면서 폭이 좁은 방법이 좋다

- `results/pnv_conformal/selection.csv`: 점수별로 '믿어도 되는 명제'를 고를 때의 실제 FDR과 power. conformal_bh는 fdr이 alpha 이하여야 하고, naive_0.5는 보장이 없다
- `results/pnv_conformal/crossfit_ppi.csv`: 심판 여러 개를 stacking으로 합친 오류율 추정

## 범위

실험은 기존 연구가 비어 있는 부분만 한다.
- 사람 라벨 소수 + LLM 심판 점수로 벤치마크 전체 오류율의 유효한 구간 추정 (PPI, PPI++, active PPI)
- Lean 인증(정밀도 1 검출기)을 층으로 떼어 내는 추정 (certified PPI)
- 유한 모집단(design-based) 관점: PPI = 차분 추정량, PPI++ = 회귀 추정량
- 명제별 판정에 FDR 보장 (conformal selection + BH)
- 직접 판정, 프롬프트 변형, 역번역을 합친 교차검증 점수와 cross-fit PPI

judge-only와 classical은 비교용 기준선이다. capture-recapture(Kansal 2026), 오류 검출 지표 개발(SHADOWBENCH, Beyond Compilation 등)은 선행연구로만 다루고 실험하지 않는다.

## 주의

- `certified_ppi(r=...)`의 Lean 인증은 **시뮬레이션**이다. 진짜 오류 중 비율 r을 정밀도 1로 잡는다고 가정한다. 실제 Lean 검사(반례, 증명 불가 판정)로 바꾸는 건 다음 단계.
- `run_bc.py`의 라벨 137개는 무작위 표본이 아니라 기각된 명제가 전부 들어간 집합이라 오류율이 높게 나온다. 방법 비교용으로만 쓴다.
