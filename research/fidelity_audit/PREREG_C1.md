# 주장 1 사전 예측 (2026-12-16, 실행 전)

주장: 합성 오류 벤치마크에서 매긴 judge 순위는 실제 오류 audit에서의 순위와 다르다.

## 쉬운 설명
judge 논문들은 보통 오류를 일부러 만들어 넣은 합성 벤치마크(FormalRx-Test 등)로 judge 성능을 비교한다.
그런데 audit에서 필요한 것은 실제로 생긴 오류를 잘 찾는 judge다.
이 실험은 여러 judge를 합성 벤치마크와 실제 오류 데이터(사람이 라벨을 단 ProofNetVerif, ConsistencyCheck)에 똑같이 돌리고,
두 쪽에서 judge 순위가 같은지 본다. 순위가 다르면 합성 벤치마크 점수만 보고 judge를 고르면 안 된다는 뜻이다.
(합성 데이터를 학습에 쓸 때 실제와 비슷한 것보다 오류 유형이 다양한 것이 중요하다는 결과는 주장 2로, 이 파일과 별개다.)

이 파일은 ConsistencyCheck 점수를 보기 전에 커밋한다. 커밋 시각이 사전 기록의 근거다.
ProofNetVerif와 FormalRx-Test 결과 일부는 이미 봤다. 그래서 예측이 실제로 걸리는 대상은 ConsistencyCheck(cc, cc_noov)다.

## 데이터
- 실제 1: ProofNetVerif 3752개 (pnv)
- 실제 2: ConsistencyCheck 전체 (cc), ProofNetVerif와 겹치는 ProofNet 문제를 뺀 것 (cc_noov)
- 합성: FormalRx-Test 7030개 중 오류 유형 비율을 유지한 1000개 표본, seed 0 (frx)

## judge (모두 같은 설정으로 세 데이터에)
direct Qwen3-4B / 8B / 14B, direct Phi-4, direct Llama-3.1-8B,
PMI(lean, nl), FormalAlign CER (Qwen3-14B, Phi-4, Llama-3.1-8B),
BC judge Qwen3-14B, 역번역 Qwen3-14B, FormalRx 1.7B / 4B / 8B

## 분석 (고정)
- 지표: AUC (p_err로 error=1 구분)
- 순위 일치: Kendall tau, 세트별 cluster bootstrap 1000회 (pnv는 문제 단위), seed 0, 95% percentile CI
- 한 세트에서 점수가 95% 미만인 judge는 그 세트에서 제외한다

## 예측
- P1. tau(pnv, cc) − max{tau(pnv, frx), tau(cc, frx)} > 0, CI가 0을 넘는다.
- P2. frx에서 AUC 1등은 FormalRx 계열이고, cc에서 1등은 FormalRx 계열이 아니다.
- P3. AUC(FormalRx-8B) − AUC(direct Qwen3-14B)가 frx에서는 양수, cc에서는 0 이하.
- P4. cc 대신 cc_noov를 써도 P1~P3의 방향이 같다.
  cc_noov 498개 중 488개가 miniF2F라서, P4는 사실상 ProofNet(학부 교재)에서 miniF2F(올림피아드)로 도메인을 바꾼 검증이다.

## 데이터 확인 (점수 보기 전)
- cc 859개: miniF2F 488개 (오류율 0.225), ProofNet 371개 (오류율 0.482)
- ProofNet 371개 중 361개가 ProofNetVerif와 같은 문제다. 같은 것은 informal 문장이고, Lean 문장은 ProofNet 공식 formalization이라 ProofNetVerif 후보와 다르다.

## 반대로 나오면
P1의 CI가 0을 포함하거나 음수면, 주장 1은 "ProofNetVerif 한 데이터에서의 관찰"로 낮춰 쓰고 그대로 보고한다.
P2, P3이 cc에서 반대로 나오면 FormalRx 비판 부분을 빼고, 결과는 그대로 싣는다.
