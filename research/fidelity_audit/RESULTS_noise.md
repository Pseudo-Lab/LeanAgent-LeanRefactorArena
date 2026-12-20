# 후속 실험 2탄 결과 요약 (2026-12-16 ~ 12-20)

데이터와 점수 파일은 올리지 않는다. 숫자는 데스크톱 실행 결과에서 옮겼다.

## 1. 사전 예측 (PREREG_C1.md, 12/16·12/17 커밋)

judge 17개를 ProofNetVerif(pnv), ConsistencyCheck(cc), FormalRx-Test 1000개 표본(frx)에 같은 설정으로 실행했다.

| 버전 | P1 차이 | 95% 구간 |
|---|---|---|
| 주 분석 | −0.235 | [−0.382, 0.118] |
| S1 (Llama·Phi-4 direct 제외) | −0.286 | [−0.381, 0.133] |
| S2 (Answer: prefix 보정) | −0.279 | [−0.382, 0.103] |

- P1, P2, P3은 틀렸다. P4는 일부만 맞았다. 미리 정한 규칙대로 주장 1은 "ProofNetVerif에서의 관찰"로 낮춘다.
- 순위 일치(tau): pnv–cc 0.50, pnv–frx 0.56, cc–frx 0.74. 1등 judge가 같을 확률: pnv–frx 0.00, cc–frx 0.33.

## 2. 노이즈 크기 (noise_probe.py, cc_noise.py)

노이즈 크기 = 같은 문제의 가장 가까운 맞는 명제와의 토큰 편집 거리 / 긴 쪽 길이.

| | 오류 거리 중앙값 | 맞는 명제끼리 기준선 |
|---|---|---|
| pnv | 0.447 | 0.081 |
| frx (맞는 명제가 있는 585개) | 0.058 | 계산 불가 |
| cc ProofNet 부분 (pnv 맞는 후보 기준, 230개) | 0.400 | 0.255 |

- pnv vs frx Mann-Whitney p ≈ 6e-193.
- cc 오류는 기준선을 빼면 pnv보다 작다 (0.145 vs 0.352).
- FormalRx 생성 프롬프트의 Minimality 규칙("Change only what the gap requires")이 합성 오류를 최소 편집으로 만든다.

## 3. 노이즈 크기별 탐지 (noise_probe.py E2)

pnv, 노이즈 4분위별 AUC (1 = 가장 미묘):

| judge | 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| direct Qwen3-14B | 0.752 | 0.859 | 0.898 | 0.927 |
| direct Qwen3-4B | 0.652 | 0.783 | 0.885 | 0.919 |
| BC judge 14B | 0.684 | 0.810 | 0.869 | 0.921 |
| FormalRx-8B | 0.793 | 0.834 | 0.840 | 0.839 |

cc ProofNet 부분에서도 같은 모양이다 (direct 14B 0.65 → 0.82, FormalRx-8B 0.76 → 0.82).

## 4. 혼합 공식 예측 (mixture_predict.py, --excess)

전체 AUC = Σ 구간 오류 비율 × 구간 AUC (정의에서 나오는 항등식). pnv 구간 성능 × cc 스펙트럼으로 cc를 예측했다.

| | 보정 안 함 | 스펙트럼 보정 | tau 차이 95% 구간 |
|---|---|---|---|
| AUC tau / 평균 절대 오차 | 0.42 / 0.115 | 0.60 / 0.066 | [−0.33, 0.47] |
| TPR@FPR10 tau / 평균 절대 오차 | 0.35 / 0.175 | 0.50 / 0.097 | [−0.11, 0.33] |

보정하면 1등(FormalRx-8B)을 맞힌다. 표본(cc 오류 97개)이 작아 순위 개선은 확정되지 않는다.

## 5. 그 밖

- noise_schedule.py (--within-type): 작은 노이즈로 학습한 probe가 가장 미묘한 실제 오류에서 낫다 (−0.015, [−0.024, −0.006]). 전체 AUC 차이는 없다.
- run_robust.sh (layer 3 × seed 3): 오류 유형 수 9/9 같은 부호·6/9 유의, Vendi 3/9 유의. 드문 유형일수록 균형 학습 이득이 크다 (Spearman −0.39 ~ −0.54, 9번 모두).
- judge_governance.py (pnv, judge 3개): 오류 95%를 잡으려면 전체의 84%를 사람이 봐야 한다. 지표마다 1등이 다르다.
- noise_gen.py, gen_lean_filter.py: 노이즈 크기를 지정한 합성 오류 생성. L1과 규칙 변환(S_ok, S_err)은 작동, L3는 수정 중.
