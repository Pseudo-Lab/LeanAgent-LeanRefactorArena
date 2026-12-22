# 실험

앞으로 진행할 에이전트 전략·하네스 실험을 실험별 하위 폴더에 둡니다.
각 실험에는 목적·방법·실행법·결론을 기록하고, 실행 후보·측정값·로그는 `runs/`에 저장합니다.
실험 파일은 작업 브랜치에서 먼저 커밋한 뒤 삭제 커밋으로 정리합니다. main에는 최종 후보·재현 코드·검증 요약을 반영하고, 실험 이력은 해당 브랜치에서 복구합니다. 실험 커밋을 main 이력에 넣지 않으려면 최종 변경을 squash merge하고 작업 브랜치를 보존합니다.

기존 코퍼스 수집·분석 및 Refactor90 코드는 커밋 `13e4072`에 보존한 뒤 제거했습니다.
코퍼스 분석 결과는 `runs/corpus-survey/`에 남아 있습니다.
팀원 웜업 최종 후보는 `../submissions/warmup/`, 표시용 결과는 `../dashboard/public/data/`에서 관리합니다.

## Refactor & Insight Loop
`refactor-insight-loop/`는 파일·모듈 단위 구조 리팩터링과 `ESSENCE.md` 본질 추출을 위한 다중 에이전트 루프(v2.1)다. 판정은 결정론적 gate·oracle·link checker만 한다. 사례로 OpenAI Abhyankar–Sathaye 증명을 다뤘다. 자체 CI는 `.github/workflows/refactor-insight-loop-ci.yml`이다.

## 팀원 웜업 결과 재검증
팀원 후보의 출처와 재검증 절차는 `../submissions/warmup/README.md`에서 관리합니다.
옛 `warmup-team-results/` 및 환경 복구의 상세 로그는 작업 브랜치의 실험 기록 커밋에 보존한 뒤 제거합니다. 과거 후보와 실행 로그는 독립적인 에이전트 풀이 탐색의 입력에서 제외합니다.
