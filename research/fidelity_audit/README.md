# fidelity_audit

Lean 벤치마크의 **명제 오류율**(Lean 명제가 원래 문제와 뜻이 다른 비율)을, 사람 라벨은 조금만 쓰고 LLM 심판 점수를 같이 써서 **유효한 95% 신뢰구간**으로 추정하는 실험 코드.

## 파일

| 파일 | 하는 일 | GPU |
|---|---|---|
| `data.py` | ProofNetVerif(사람 라벨 3,752쌍)를 `data/pnv.jsonl`로 변환 | 아니오 |
| `judge.py` | 로컬 LLM이 명제마다 오류 확률을 매김 (Yes/No 다음 토큰 확률, 생성 없음) | 예 |
| `estimators.py` | 추정기: 기준선(judge-only, classical) + PPI, PPI++, active PPI, Lean 인증 층 PPI | 아니오 |
| `crosscheck.py` | 역번역 교차검증 (Lean Workbook 방식): Lean 명제를 자연어로 되옮긴 뒤 원문과 같은 문제인지 same/different 확률. 중간에 꺼져도 같은 명령으로 이어서 돈다 | 예 |
| `conformal.py` | 명제별 판정(conformal selection + BH, FDR 보장)과 여러 심판을 합친 cross-fit PPI | 아니오 |
| `curve.py` | 심판별로 AUC, classical 대비 필요한 사람 라벨 비율(실측과 이론값), conformal 판정의 FDR·power를 정리 | 아니오 |
| `design.py` | 사람 라벨을 붙일 명제를 고르는 방식(무작위, 교재별·점수 구간별 층화, active 표집)에 따라 필요한 라벨이 어떻게 달라지는지 비교 | 아니오 |
| `plot_design.R` | design.py 결과 그림 (ggplot2) | 아니오 |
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

# 2-1) 역번역 교차검증 (Lean Workbook 방식, 생성이 들어가 judge.py보다 느리다)
#   역번역은 한 번만 만들고, 비교는 모델을 바꿔 가며 돌린다. 둘 다 중간에 끊겨도 같은 명령으로 이어서 돈다
python crosscheck.py informalize --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out back/q14b.jsonl --limit 20
python crosscheck.py informalize --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out back/q14b.jsonl
python crosscheck.py compare --data data/pnv.jsonl --back back/q14b.jsonl --model Qwen/Qwen3-14B --load-4bit --out scores/q14b_backtrans.jsonl

# 3) 비교
python simulate.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/pnv
python conformal.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/pnv_conformal
python curve.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/curve --alpha 0.1
python curve.py --data data/pnv.jsonl --scores scores/*.jsonl --out results/curve_a02 --alpha 0.2

# 4) 표집 설계 비교 (직접 판정 파일을 먼저, 역번역 파일을 두 번째로)
python design.py --data data/pnv.jsonl --scores scores/q14b_strict.jsonl scores/q14b_backtrans.jsonl --out results/design_14b
python design.py --data data/pnv.jsonl --scores scores/q8b_strict.jsonl scores/q8b_backtrans.jsonl --out results/design_8b
Rscript plot_design.R results/design_14b/design.csv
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

## 역번역 결과 (`results/curve_bt/`, ProofNetVerif 3,752쌍)

프롬프트는 Lean Workbook(Ying et al., 2024) 공개 코드(InternLM/InternLM-Math `leanworkbook/`, Apache-2.0)의 역번역·NLI 프롬프트를 그대로 썼다. 원 논문은 비교 답의 마지막 단어(same/different)만 보지만, 여기서는 이유를 먼저 쓰게 한 뒤 `Final answer: **` 다음 토큰의 same/different 확률을 점수로 쓴다. 역번역과 비교 모두 Qwen3-14B(4bit).

`python curve.py --data data/pnv.jsonl --scores sel/*.jsonl --out results/curve_bt --alpha 0.2` (n = 100)

| 심판 | AUC | rho | 필요한 사람 라벨 (PPI++) | coverage | 구간 폭 (classical 0.178) | FDR (0.5 임계값) | FDR / power (conformal + BH) |
|---|---|---|---|---|---|---|---|
| 역번역 | 0.810 | 0.547 | 75% | 0.933 | 0.148 | 0.338 | 0.048 / 0.002 |
| 직접 판정 | 0.867 | 0.537 | 72% | 0.941 | 0.148 | 0.272 | 0.131 / 0.215 |
| 두 점수 평균 | 0.887 | 0.623 | 65% | 0.937 | 0.138 | 0.301 | 0.134 / 0.221 |

- `combo_14b`(두 점수 평균 파일)와 curve.py가 자동으로 만드는 `ensemble_mean`은 같은 점수라 csv에 두 줄로 나온다.
- 두 점수의 상관은 0.52. 역번역이 놓친 오류 418개 중 276개를 직접 판정이 잡았다.
- 역번역 점수는 97%가 0.01 미만 또는 0.99 초과라 동점이 많아서 conformal selection이 거의 아무것도 고르지 못한다(power 0.002). 단독 판정기보다 다른 점수에 더하는 신호로 쓴다.
- 놓친 오류 몇 건을 보면 역번역이 Lean 명제를 그대로 옮기지 않고 원문 쪽으로 다듬는 경우가 있다. 예: Munkres 43_2에서 Lean 명제에 없는 조건을 역번역이 덧붙임.

### 비교 모델을 8B로 바꾼 결과 (`results/curve_bt8/`)

역번역 문장은 위와 같은 14B 결과를 쓰고, 비교만 Qwen3-8B(4bit)로 했다. 8B는 설명 끝에 답을 먼저 써 버리고 `Final answer: **` 뒤에서는 답을 반복하지 않아서, 설명 마지막 문단에 굵게 쓴 답이 있으면 그 답 단어 바로 앞에서 확률을 본다(`answer_at: own`). 없으면 예전처럼 `Final answer: **`를 붙인다(`appended`). 14B 결과에 이 규칙을 적용해 보면, 설명에 답이 있는 2,418개 중 2,417개에서 기존 점수와 판정이 같다.

| | 8B | 14B |
|---|---|---|
| 직접 판정 AUC | 0.843 | 0.867 |
| 역번역 AUC | 0.759 | 0.810 |
| 두 점수 평균 AUC | 0.857 | 0.887 |
| 평균 - 직접 (bootstrap 95% 구간) | +0.014 (0.005, 0.023) | +0.020 (0.011, 0.028) |
| 필요한 사람 라벨, PPI++ 이론값 | 74% → 69% | 71% → 61% |

- 직접 8B + 역번역 14B는 AUC 0.883 (직접 8B 대비 +0.040, 구간 0.031~0.050). 합쳤을 때의 이득은 역번역 쪽 비교 모델 품질에 더 크게 좌우된다.
- 8B 역번역은 맞는 명제의 52%를 오류로 판정한다(14B는 28%).
- 8B는 설명이 길어 약 2,170개가 384토큰에서 잘렸다. 8B 역번역이 약한 이유에 토큰 제한이 섞여 있을 수 있다.
- n = 100 반복 실험의 PPI++ 실측값은 같은 점수에서도 69%와 73%로 갈릴 정도로 흔들려서 표에는 이론값(1 - rho^2)을 적었다.

## 표집 설계 비교 (`results/design_14b/`, `results/design_8b/`)

같은 기대 라벨 수 n(50, 100, 200, 400)에서 1,000번 반복. 숫자는 classical(무작위 표집, 사람 라벨만)과 같은 정밀도에 필요한 라벨 비율(%)이고, 반복에 따른 흔들림이 ±6~8 정도라 그 안의 차이는 같은 수준으로 본다.

| 방법 (14B 두 점수 평균) | n = 50 | 100 | 200 | 400 |
|---|---|---|---|---|
| ppi++ (무작위 표집) | 65 | 65 | 58 | 62 |
| strat_score_ppi++ (점수 구간 5개로 층화) | 65 | 62 | 59 | 56 |
| strat_book_ppi++ (교재별 층화) | 64 | 61 | 59 | 54 |
| strat_agree_ppi++ (두 판정 일치 패턴 4그룹으로 층화) | 66 | 67 | 60 | 62 |
| active_agree (파일럿 20% 후 4그룹별 오차로 표집) | 111 | 85 | 77 | 71 |
| active (pi ∝ sqrt(f(1-f)), Zrnic & Candès 2024) | 137 | 139 | 111 | 113 |

- 어떤 설계도 55~65% 아래로 내려가지 않는다. 14B 두 점수 평균의 이론값 1 - rho^2 = 61%와 같은 수준이라, 라벨을 더 줄이려면 표집이 아니라 심판(또는 Lean 검사 같은 추가 정보)을 바꿔야 한다.
- 단일 심판에서 active 규칙은 classical보다 나쁘다(14B 직접 판정 169~203%, 역번역 189~351%). 점수가 거의 0/1에 몰려 있는데 그런 명제에서도 오류가 많아서, 뽑힐 확률이 아주 작은 명제가 걸릴 때 분산이 커진다. 14B 직접 판정 n = 50에서는 coverage가 0.836까지 떨어진다.
- 14B 직접 판정 하나만 쓸 때는 점수 구간 층화(59~67%)가 ppi++(71~77%)보다 낫다. 점수가 0/1 근처에 몰린 심판은 PPI++의 선형 보정보다 구간별 평균이 잘 맞는다.
- 교재별 오류율은 41~90%로 차이가 있지만 교재 층화만으로는(strat_book_classical) 거의 이득이 없다.
- 두 판정이 모두 "정상"이라고 한 명제도 실제 오류율이 14B 22%(645개 중), 8B 31%(640개 중)이다.
- 8B도 같은 패턴이고 전체적으로 몇 점씩 나쁘다.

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
