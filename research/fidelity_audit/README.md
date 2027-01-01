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
| `design.py` | human label을 붙일 문제를 고르는 sampling design(random sampling, 수학 분야별·judge 점수 구간별 stratified sampling, active sampling)에 따라 필요한 label이 어떻게 달라지는지 비교 | 아니오 |
| `pmi.py` | 생성 없이 log-likelihood만으로 매기는 judge 점수: domain-conditional PMI (Surface Form Competition 방식), FormalAlign certainty score | 예 |
| `bc_judge.py` | Beyond Compilation(Zhang et al., 2026)의 faithfulness judge 프롬프트(MIT)를 로컬 Qwen3 + thinking으로 실행, 0~10점 기댓값을 점수로 사용 | 예 |
| `formalrx_judge.py` | FormalRx(Wang et al., ICML 2026; 합성 오류로 fine-tuning한 verifier)를 judge로 실행. 프롬프트는 논문 LaTeX 원본 부록에서 그대로 가져옴 | 예 |
| `run_formalrx.sh` | FormalRx 1.7B/4B/8B를 실제 오류와 합성 오류(FormalRx-Test)에 모두 실행 | 예 |
| `synth_gap.py` | 합성 오류와 실제 오류에서의 AUC, 클래스별 Wasserstein-1 거리, 기존 judge에 더했을 때의 이득(문제 단위 bootstrap) | 아니오 |
| `plot_synth_gap.R` | synth_gap.py 결과 그림 | 아니오 |
| `lean_check.py` | ProofNetVerif 명제가 타입체크되는지 Lean으로 확인 (LeanInteract, Lean v4.8.0 + Mathlib; 정답 명제는 쓰지 않음) | 아니오 (CPU, Lean 필요) |
| `lean_ppi.py` | 타입체크 실패 명제를 certified 층으로 떼어 내고 나머지에서만 PPI++ | 아니오 |
| `hidden.py` | direct judge 프롬프트에서 답 직전 위치의 hidden state(세 층)를 저장 | 예 |
| `synth_probe.py` | 합성 오류 유형 묶음별로 probe를 학습해 실제 오류 성능과 Wasserstein 거리(POT)의 관계를 봄 | 아니오 |
| `stack_auc.py` | 점수별 AUC, 여러 점수를 순위 평균·logistic regression·gradient boosting으로 합친 AUC와 1 - rho^2 | 아니오 |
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

# 4) sampling design 비교 (직접 판정 파일을 먼저, 역번역 파일을 두 번째로)
python design.py --data data/pnv.jsonl --scores scores/q14b_strict.jsonl scores/q14b_backtrans.jsonl --out results/design_14b
python design.py --data data/pnv.jsonl --scores scores/q8b_strict.jsonl scores/q8b_backtrans.jsonl --out results/design_8b
Rscript plot_design.R results/design_14b/design.csv

# 5) likelihood 기반 judge (PMI, FormalAlign certainty)
python pmi.py score --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out pmi/q14b.jsonl
python stack_auc.py --data data/pnv.jsonl --out results/pmi_14b \
    --scores direct=scores/q14b_strict.jsonl backtrans=scores/q14b_backtrans.jsonl \
             pmi_lean=scores/q14b_pmi_lean.jsonl pmi_nl=scores/q14b_pmi_nl.jsonl cer=scores/q14b_formalalign_cer.jsonl \
    --combos direct,backtrans direct,backtrans,pmi_lean direct,backtrans,pmi_lean,pmi_nl,cer pmi_lean,pmi_nl,cer

# 6) Beyond Compilation judge (약 3시간 반)
python bc_judge.py --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --out scores/q14b_bcjudge.jsonl
python stack_auc.py --data data/pnv.jsonl --out results/bcj_14b \
    --scores direct=scores/q14b_strict.jsonl backtrans=scores/q14b_backtrans.jsonl bcjudge=scores/q14b_bcjudge.jsonl \
             pmi_lean=scores/q14b_pmi_lean.jsonl pmi_nl=scores/q14b_pmi_nl.jsonl cer=scores/q14b_formalalign_cer.jsonl \
    --combos direct,backtrans direct,bcjudge direct,backtrans,bcjudge direct,backtrans,pmi_lean,pmi_nl,cer direct,backtrans,bcjudge,pmi_lean,pmi_nl,cer

# 7) 합성 오류로 학습한 judge (FormalRx, 4bit, 세 크기 합쳐 1시간 이내)
EXTRA="--load-4bit" bash run_formalrx.sh
python synth_gap.py --data data/pnv.jsonl --syn data/frx_test.jsonl \
    --base direct=scores/q14b_strict.jsonl backtrans=scores/q14b_backtrans.jsonl \
    --judge FormalRx-1.7B=scores/frx1.7B.jsonl,scores/frx1.7B_on_frxtest.jsonl \
            FormalRx-4B=scores/frx4b.jsonl,scores/frx4b_on_frxtest.jsonl \
            FormalRx-8B=scores/frx8b.jsonl,scores/frx8b_on_frxtest.jsonl \
    --out results/formalrx
Rscript plot_synth_gap.R results/formalrx/synth_gap.csv

# 8) Lean 타입체크와 certified 층 (pip install lean-interact && install-lean 먼저)
python lean_check.py --out scores/lean_typecheck.jsonl
python lean_ppi.py --data data/pnv.jsonl --lean scores/lean_typecheck.jsonl \
    --judges "direct+backtrans=scores/q14b_strict.jsonl,scores/q14b_backtrans.jsonl" \
             "direct+backtrans+formalrx8b=scores/q14b_strict.jsonl,scores/q14b_backtrans.jsonl,scores/frx8b.jsonl" \
    --out results/lean

# 9) 합성 오류 묶음과 Wasserstein (hidden state 약 300MB, 생성 없음)
python hidden.py --data data/pnv.jsonl --model Qwen/Qwen3-14B --load-4bit --prefix "**Answer:" --out hidden/pnv_q14b
python hidden.py --data data/frx_test.jsonl --model Qwen/Qwen3-14B --load-4bit --prefix "**Answer:" --out hidden/frxtest_q14b
for L in 0 1 2; do python synth_probe.py --real-hidden hidden/pnv_q14b --syn-hidden hidden/frxtest_q14b \
    --data data/pnv.jsonl --syn data/frx_test.jsonl --base scores/q14b_strict.jsonl scores/q14b_backtrans.jsonl \
    --layer $L --out results/synth_probe_L$L; done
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

## Sampling design 비교 (`results/design_14b/`, `results/design_8b/`)

같은 기대 라벨 수 n(50, 100, 200, 400)에서 1,000번 반복. 숫자는 classical(random sampling, human label만)과 같은 정밀도에 필요한 라벨 비율(%)이고, 반복에 따른 흔들림이 ±6~8 정도라 그 안의 차이는 같은 수준으로 본다.

| 방법 (14B 두 점수 평균) | n = 50 | 100 | 200 | 400 |
|---|---|---|---|---|
| ppi++ (random sampling) | 65 | 65 | 58 | 62 |
| strat_score_ppi++ (judge 점수 구간 5개로 stratified sampling) | 65 | 62 | 59 | 56 |
| strat_book_ppi++ (수학 분야별 stratified sampling) | 64 | 61 | 59 | 54 |
| strat_agree_ppi++ (두 judge 판정 일치 패턴 4그룹으로 stratified sampling) | 66 | 67 | 60 | 62 |
| active_agree (pilot 20% 후 4그룹별 오차로 active sampling) | 111 | 85 | 77 | 71 |
| active (pi ∝ sqrt(f(1-f)), Zrnic & Candès 2024) | 137 | 139 | 111 | 113 |

- 어떤 설계도 55~65% 아래로 내려가지 않는다. 14B 두 점수 평균의 이론값 1 - rho^2 = 61%와 같은 수준이라, label을 더 줄이려면 sampling이 아니라 judge(또는 Lean 검사 같은 추가 정보)을 바꿔야 한다.
- 단일 judge에서 active sampling은 classical보다 나쁘다(14B 직접 판정 169~203%, 역번역 189~351%). 점수가 거의 0/1에 몰려 있는데 그런 명제에서도 오류가 많아서, 뽑힐 확률이 아주 작은 명제가 걸릴 때 분산이 커진다. 14B 직접 판정 n = 50에서는 coverage가 0.836까지 떨어진다.
- 14B 직접 판정 하나만 쓸 때는 점수 구간 층화(59~67%)가 ppi++(71~77%)보다 낫다. 점수가 0/1 근처에 몰린 심판은 PPI++의 선형 보정보다 구간별 평균이 잘 맞는다.
- 수학 분야(문제 출처 교과서: Rudin 해석학, Munkres 위상수학, Herstein 대수학 등)별 오류율은 41~90%로 차이가 있지만, 분야별 stratified sampling만으로는(strat_book_classical) 거의 이득이 없다. 같은 분야 안의 차이가 훨씬 크다.
- 두 판정이 모두 "정상"이라고 한 명제도 실제 오류율이 14B 22%(645개 중), 8B 31%(640개 중)이다.
- 8B도 같은 패턴이고 전체적으로 몇 점씩 나쁘다.

## Log-likelihood score: PMI, FormalAlign certainty (`results/pmi_14b/`)

생성 없이 고정된 Qwen3-14B(4bit)가 문장에 매기는 log-likelihood만으로 점수를 매긴다. 학습처럼 likelihood를 최대화하는 것이 아니라 계산해서 judge 점수로 쓴다.
- `pmi_nl` = [log p(원문 | Lean) - log p(원문 | "자연어 문제를 써라")] / 원문 토큰 수
- `pmi_lean` = [log p(Lean | 원문) - log p(Lean | "Lean 명제를 써라")] / Lean 토큰 수
- `cer` = exp(log p(Lean | 원문) / Lean 토큰 수). FormalAlign(Lu et al., ICLR 2025)의 certainty score. FormalAlign의 다른 항(fine-tuning한 모델의 hidden state 유사도)은 모델이 공개되지 않아 뺐다.

PMI는 Surface Form Competition(Holtzman et al., EMNLP 2021)의 domain-conditional PMI를 따른다. 그 저장소(peterwestuw/surface-form-competition)에 라이선스 파일이 없어 코드는 복사하지 않고 같은 방식으로 다시 썼다. 평균 PMI는 mutual information I(X;Y) = E_y KL(p(x|y) || p(x))의 추정치다. 3,752쌍 계산에 약 30분.

| judge | AUC | 같은 문제 안 AUC | rho | 필요한 human label 이론값 (1 - rho^2) |
|---|---|---|---|---|
| direct (14B) | 0.867 | 0.739 | 0.537 | 71% |
| back-translation (14B) | 0.810 | 0.761 | 0.547 | 70% |
| pmi_lean | 0.631 | 0.643 | 0.209 | 96% |
| cer (FormalAlign) | 0.622 | 0.647 | 0.194 | 96% |
| pmi_nl | 0.532 | 0.536 | 0.051 | 100% |
| direct + back-translation | 0.878 | 0.808 | 0.633 | 60% |
| direct + back-translation + PMI 3개 | 0.883 | 0.813 | 0.639 | 59% |

여러 점수를 합칠 때는 logistic regression을 쓰고(아래 표; csv에는 순위 평균과 gradient boosting도 있다), 같은 문제의 Lean 후보가 train/test에 나뉘지 않게 문제 단위 5-fold로 나눴다.

- likelihood 기반 점수는 혼자서도 약하고(AUC 0.53~0.66), 두 judge에 더해도 1 - rho^2가 60%에서 59%로 거의 그대로다.
- ProofNetVerif의 오류는 조건 하나가 빠지거나 타입이 바뀌는 정도라 바뀌는 토큰이 적고, 문장 전체 확률 평균에는 잘 드러나지 않는다. 확률은 뜻보다 표현이 흔한지에 더 좌우된다.
- FormalAlign은 fine-tuning한 모델과 인위적으로 만든 오류로 평가했는데, 사람이 라벨링한 실제 오류에서는 같은 certainty score가 AUC 0.62다.
- pmi_nl은 원문 문장 길이와 LaTeX 표기가 문제마다 달라 문제 간 비교가 안 되고, 같은 문제 안에서 비교해도(0.536) 거의 정보가 없다.

## Beyond Compilation judge (`results/bcj_14b/`)

Beyond Compilation(Zhang et al., 2026; github.com/grenadeComing/beyond-compilation, MIT License)의 `code/judge/judge_gpt.py` system prompt와 user 메시지를 그대로 쓴다. 원 논문은 GPT-5.2(reasoning effort medium)로 JSON {faithful, grade 0~10, thought}를 받고 grade 9 이상을 faithful로 보며, 사람 다수결과 91.5% 일치한다고 보고한다.

바꾼 것: 모델은 Qwen3-14B(4bit), reasoning 대신 Qwen3 thinking을 768토큰까지 쓰고(3,752개 중 58개는 잘려서 닫음), JSON을 생성하지 않고 `"faithful":` 뒤 true/false 확률과 `"grade": ` 뒤 0~10 확률을 읽는다. 점수는 p_err = 1 - E[grade]/10. Lean 컴파일 결과가 아직 없어 모든 명제에 `compile_pass = True`를 줬다(ProofNetVerif에는 타입체크가 안 되는 예측도 있고 모두 오류로 라벨링돼 있다). 3,752개에 약 3시간 반.

| judge | 합치는 방식 | AUC | 필요한 human label 이론값 (1 - rho^2) |
|---|---|---|---|
| direct | 단독 | 0.867 | 71% |
| back-translation | 단독 | 0.810 | 70% |
| BC judge | 단독 | 0.826 | 72% |
| direct + back-translation | gradient boosting | 0.884 | 58% |
| direct + back-translation + BC judge | gradient boosting | 0.890 | 58% |
| 위 셋 + PMI 3개 | gradient boosting | 0.890 | 58% |

- 처음 40개로 시험했을 때는 AUC 0.907~0.932였지만 전체에서는 0.826. 40개는 표본이 작아 흔들린다.
- BC judge는 direct judge와 순위 상관 0.82로 거의 같은 정보를 담고 있어서 더해도 바닥값이 그대로다. back-translation과의 상관은 0.55이고, 지금까지 실제로 다른 정보를 더한 것은 back-translation뿐이다.
- logistic regression은 0 근처에 몰린 BC judge 점수를 잘 못 맞춰서(direct + BC judge 0.843으로 direct 단독보다 낮음) 순위 평균과 gradient boosting으로 다시 확인했다. 결론은 같다.
- 같은 Qwen3-14B로 만든 네 종류의 judge(direct, back-translation, BC judge + thinking, likelihood)를 어떻게 합쳐도 필요한 human label은 약 58~60%에서 막힌다. 프롬프트나 방식만으로는 부족하고, 더 큰 모델이나 Lean 검사처럼 다른 종류의 신호가 필요하다.

## 합성 오류로 학습한 judge: FormalRx (`results/formalrx/`)

FormalRx(Wang et al., ICML 2026)는 Claude-Sonnet-4로 28가지 오류를 Lean 명제에 주입해 만든 합성 오류 약 5만 6천 개로 Qwen3를 fine-tuning한 verifier다. 모델(Hugging Face LARK-Lab/FormalRx-1.7B, 4b, 8b)은 라이선스 표기가 없고, 합성 테스트셋 FormalRx-Test(7,030개, 오류 75%)는 Apache-2.0이다. 프롬프트는 논문 LaTeX 원본(부록 "Diagnostic Annotation Prompt for Training and Evaluation")을 그대로 쓰고, user 메시지 형식은 논문에 없어서 부록 예시의 "Informal Problem"/"Formal Statement" 제목을 따랐다. 답변을 `[ANSWER_BEGIN]\nSemantic Alignment:`까지 채우고 다음 토큰의 Aligned/Misaligned 확률을 점수로 쓴다. 다른 judge와 맞춰 4bit로 돌렸다.

| | FormalRx-1.7B | FormalRx-4B | FormalRx-8B |
|---|---|---|---|
| 합성 오류 AUC | 0.899 | 0.925 | 0.919 |
| 실제 오류 AUC | 0.776 | 0.787 | 0.820 |
| 실제 오류 1 - rho^2 | 79% | 77% | 72% |
| W1, 오류인 명제끼리 (합성 vs 실제) | 0.138 | 0.115 | 0.138 |
| W1, 맞는 명제끼리 | 0.040 | 0.082 | 0.031 |
| direct와 순위 상관 | 0.46 | 0.52 | 0.54 |
| direct + back-translation에 더했을 때 AUC | 0.884 → 0.894 | 0.884 → 0.891 | 0.884 → 0.900 |
| 1 - rho^2 감소 (%p, bootstrap 95% 구간) | 1.6 (-0.7, 4.0) | 1.1 (-1.0, 3.1) | 3.3 (1.2, 5.5) |

조합은 점수 순위 평균이고, 구간은 문제 단위 bootstrap 1,000번.

- 합성 오류에서 실제 오류로 넘어가면 AUC가 0.10~0.14 떨어진다. 합성 AUC는 4B가 가장 높지만 실제 AUC는 8B가 가장 높아서, 합성 데이터 성능으로 judge를 고르면 실제 성능을 잘못 짚을 수 있다.
- FormalRx는 같은 Qwen3-14B로 만든 judge들과 순위 상관이 0.4~0.5로 낮아 다른 정보를 담는다. 8B는 기존 두 judge에 더했을 때 1 - rho^2를 유의하게 낮춘 첫 judge다(구간이 0을 포함하지 않음). 1.7B, 4B는 구간이 0을 포함한다.
- 합성과 실제의 차이는 클래스별로 다르다. 8B는 실제 오류를 합성 오류보다 덜 확신하고(오류 쪽 W1 0.138, 평균 점수 0.875 → 0.737), 4B는 실제로 맞는 명제를 더 의심한다(맞는 쪽 W1 0.082, 평균 0.228 → 0.307).
- 모델이 세 개뿐이라 W1과 1 - rho^2 사이의 관계를 일반화하기는 이르다.

## Lean 타입체크로 만든 certified 층 (`results/lean/`)

정답 형식화 없이 할 수 있는 Lean 검사로 "타입체크가 되는가"만 본다. 실제 감사에서는 정답이 없으니 정답과 비교하는 BEq+는 쓰지 않았다. Lean 실행은 LeanInteract(Poiroux et al., MIT; ProofNetVerif 저자들의 도구)를 쓰고, 방식은 그 저장소의 `examples/beq_plus.py`를 따랐다(Lean v4.8.0 + Mathlib, header + 명제 `:= sorry`를 돌려 `lean_code_is_valid()`로 판정). 속도를 위해 `import Mathlib` 환경을 한 번 만들어 재사용한다. 3,752개 확인에 몇 분.

- 타입체크 실패 268개(7.1%), 이 중 사람 라벨이 "맞음"인 것은 0개(정밀도 1), 판정 못 함 0개. 오류 2,610개 중 약 10%를 사람 없이 확정한다.
- 이 268개를 certified 층으로 떼어 내고 human label은 나머지 3,484개에서만 뽑는다. theta = c + (1 - c) * theta_rest.

필요한 human label (classical = 100, 1,000번 반복)

| judge | 방법 | n = 50 | 100 | 200 | 400 |
|---|---|---|---|---|---|
| direct + back-translation | ppi++ | 68 | 60 | 60 | 65 |
| | ppi++, 타입체크 실패를 점수에만 반영 | 62 | 54 | 57 | 59 |
| | certified ppi++ | 56 | 51 | 52 | 54 |
| + FormalRx-8B | ppi++ | 58 | 59 | 58 | 59 |
| | certified ppi++ | 49 | 51 | 46 | 50 |

- coverage는 모든 방법에서 0.93~0.96.
- 같은 14B로 프롬프트만 바꾼 judge들은 약 58~60%에서 막혔고, 합성 오류로 학습한 FormalRx-8B를 더하면 56~58%, Lean certified 층까지 쓰면 46~51%로 내려간다.
- Lean 정보는 점수에 섞는 것보다 층으로 나눠 쓰는 쪽이 낫다.

## 합성 오류 구성과 Wasserstein 거리 (`results/synth_probe*/`)

합성 오류(FormalRx-Test)의 어떤 부분으로 학습하느냐에 따라 실제 오류에서의 쓸모가 어떻게 달라지는지 본다. Qwen3-14B(4bit)의 hidden state(20, 30, 40층)를 PCA 64차원으로 줄이고, 오류 유형 19개(100개 이상인 유형) 중 1~8개를 무작위로 고른 묶음 80개를 만든다. 묶음마다 오류 300개와 합성의 맞는 명제 300개로 logistic probe를 학습해 실제 명제에 점수를 매긴다. Wasserstein 계산은 POT(Flamary et al., JMLR 2021, MIT)를 쓴다.

거리는 처음에 hidden state 공간의 sliced W1 두 가지(라벨 없이 / 오류끼리)만 정해 두었고, 관계가 보이지 않아 결과를 보기 전에 판정 점수 공간의 1차원 W1 하나를 추가했다. 점수 공간 거리는 학습에 안 쓴 같은 유형의 합성 명제와 실제 명제 사이에서 잰다.

거리와의 Spearman 상관 (30층, 묶음 80개)

| 거리 | 실제 오류 AUC | probe 단독 1 - rho^2 | 기존 judge에 더했을 때 이득 |
|---|---|---|---|
| hidden state, 라벨 없이 | -0.07 | 0.06 | 0.08 |
| hidden state, 오류끼리 | -0.13 | 0.15 | 0.04 |
| 점수 공간, 라벨 없이 | 0.18 | -0.10 | 0.23 (p = 0.04) |
| 점수 공간, 오류끼리 | -0.31 (p = 0.005) | 0.43 (p < 0.001) | -0.12 |

- hidden state 공간의 Wasserstein 거리는 세 층 모두에서 성능과 관계가 없다.
- 실제 라벨 없이 잰 거리는 감사 전 진단 지표로 쓸 수 없다. 점수 공간에서는 오히려 반대 방향(거리가 클수록 이득이 큼)으로 약하게 나왔고, 12개 검정을 생각하면 우연일 수 있다.
- 오류끼리 잰 점수 공간 거리는 예상한 방향으로 유의하다(30층, 40층에서 같은 방향; 20층은 관계 없음). 다만 실제 오류 라벨이 있어야 잴 수 있고, 실제 오류 점수가 낮으면 AUC도 낮아지는 부분이 있어 일부는 정의상 따라 나오는 관계다.
- 성능을 더 잘 설명하는 것은 오류 유형의 다양성이다. 묶음의 유형 수와 실제 AUC의 Spearman 상관 0.39 (p < 0.001), 이득과 0.33 (p = 0.003). 유형 1개는 AUC 0.73, 3개 이상은 0.81~0.83. 어떤 유형인지도 중요해서 Range Error 하나만으로는 거의 무작위 수준이고, Missing Premise가 들어간 묶음이 상위권이다.
- 고정된 14B의 hidden state에 선형 probe 하나를 붙여 합성 데이터 600개로만 학습해도 실제 오류 AUC가 최대 0.869로 direct judge(0.867)와 같은 수준이다.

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
