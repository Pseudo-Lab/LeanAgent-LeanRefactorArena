# Refactor & Insight Loop (v2.1)

이 실험은 기계 검증된 Lean 4 / Mathlib 증명을 대상으로 두 가지를 하는 다중 에이전트 루프다.
- 리팩터링: 더 짧고, 더 일반적이고, 더 Mathlib다운 코드로 바꾼다.
- 핵심 아이디어 추출: 증명의 본질을 뽑아 `ESSENCE.md`로 정리한다.

어떤 LLM도 자기 결과를 채점하지 않는다.
영문 상세 문서는 [README.en.md](README.en.md), 설계와 구현의 대응은 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)에 있다.

## 목적

- **G1 리팩터링**
  - frozen theorem의 명제는 그대로 둔다(sha256 고정).
  - 코드 길이를 줄이고, 증명을 일반화하고, Mathlib 정리로 대체한다.
- **G2 본질 추출**: `ESSENCE.md`의 모든 주장에 근거 배지를 붙인다.
  - `[L: decl]` Lean 커널로 검증됨
  - `[C: id]` mutation test를 거친 oracle 계산
  - `[P]` 손 증명
  - `[Lit]` 문헌
  - `[Q]` 열린 질문
- **G3 폐루프**: 검증된 `[P]`/`[C]` 통찰을 formalize 라운드로 넘겨 `[L]`로 승격한다.

Arena의 증명 단축(토큰·heartbeat) 파이프라인과는 축이 다르다.
여기서는 **파일·모듈 단위의 구조 리팩터링**과 **수학적 통찰의 검증 가능한 정리**를 다룬다.

## 방법

```
Layer 0  targets.toml       frozen contract(sha256) · scope 정책 · oracle
Layer 1  결정론적 코어      Orchestrator · Static Analyzer · Gate v2 · Integrator v2 · Oracle+mutation
Layer 2  LLM 4역할          Theorist-Planner(RO) · Refactorer×N(RW, worktree)
                            Blind Critic(도구 없음; PASS/VETO+체크리스트+pairwise) · Distiller(RO) → Auditor(RO)
Layer 3  프로토콜           Phase 0 → Round 1..R → Phase 2(≤2 cycle) → Phase 3 → Phase 4
```

- **합격 판정**: 결정론적 모듈만 판정한다.
  - Gate v2: build, sorry, 계약 검사(root namespace에서 다시 체크해 shadowing 차단), 공리, bypass 스캔, `leanchecker` replay
  - oracle과 mutation test
  - link checker
- **LLM의 역할**: 제안, 비판(VETO), 순위만 낸다.
- **권한 격리**: Claude Code의 `--allowedTools`/`--disallowedTools`로 강제한다.
  - Critic: 도구 없이 빈 tempdir에서 실행
  - Refactorer: editable glob 안에서만 쓰기, gate 호출 최대 4회
- **통합**: Integrator가 3-way apply → 메인 트리에서 gate 재실행 → 제안 하나당 커밋 하나 → ledger 기록 순으로 처리한다. 에이전트가 스스로 보고한 내용은 읽지 않는다.

## 실행법

```bash
cd experiments/refactor-insight-loop
pip install -e ".[dev]"            # Python ≥ 3.11
pytest -q && ruff check src tests  # Lean 없이 단위 테스트 29개

cd examples/abhyankar-sathaye
./setup.sh ~/as-project            # openai/math@231fff3 sparse clone + Mathlib 고정 + 빌드
lrl gate   --config targets.toml --root ~/as-project
lrl oracle --config targets.toml --root ~/as-project

# 오프라인 replay: 기록된 에이전트 출력을 재생하고, 판정 모듈은 모두 실제로 실행
lrl run --config targets.toml --root ~/as-project --run-dir ~/as-runs/replay \
        --rounds 1 --phase3 --replay-fixtures replay
# 실제 에이전트 실행(claude CLI 필요)
lrl run --config targets.toml --root ~/as-project --run-dir ~/as-runs/1 --rounds 2 --phase3
```

다른 증명에 적용하려면 `targets.toml`을 새로 쓰고, 필요하면 독립 oracle 스크립트도 작성한다.
예시는 [examples/abhyankar-sathaye/targets.toml](examples/abhyankar-sathaye/targets.toml)에 있다.

## 결과 (2026-12-22, 사례 #1: OpenAI Abhyankar–Sathaye 반례)

대상은 `openai/math@231fff3`이고, Lean v4.34.1과 Mathlib `d13f23b7`을 썼다. 2코어 머신에서 replay로 end-to-end 실행했고 약 10분 걸렸다.

| 단계 | 결과 |
|---|---|
| Phase 0 | baseline accept(1083줄); oracle 28/28 통과, mutation 16/16 탐지 |
| Round 1 | 5건 모두 scope·gate·`leanchecker` 통과 후 merge, 1083 → 989줄 |
| Phase 2 | 일부러 넣은 깨진 `[L]` 링크를 link checker가 거부 → 재작성 후 CLEAN |
| Phase 3 | `[P]/[C]` 주장이 formalize 제안으로 이어짐 → `FibreFamily.fibreEquiv` merge(`[L]`로 승격) |
| Phase 4 | `.lake/build` 삭제 후 클린 빌드, gate, replay 모두 accept |

전체 기록은 [docs/case-study-abhyankar-sathaye.md](docs/case-study-abhyankar-sathaye.md)와 `docs/case-study-run/`(ledger, ESSENCE, link 보고서, 커밋 목록)에 있다.

## 결론과 한계

- **이번 replay에서 실제로 실행된 부분**: 결정론적 코어 전체. 즉 Lean, gate, git, oracle, link check.
- **재생된 부분**: 에이전트 출력은 session 1 기록과 직접 작성한 fixture다. Critic과 ranker는 기본값(PASS, 무승부)으로 처리했다.
- **`ClaudeCodeRunner`**: argv와 권한 구성만 테스트로 확인했다. 실제 모델 호출은 아직 하지 않았다.
- **수학적 결과 정정**: 사례 연구의 일부 주장을 OpenAI의 기존 결과 기준으로 바로잡았다. 자세한 내용은 [ARCHITECTURE.md의 §6 정정](docs/ARCHITECTURE.md#corrections-to-spec-6-case-study-1)에 있다.
  - ℂ 위 relative form은 이미 OpenAI `CommutingDerivations`에 있다.
  - 4차원 Kaliman형 반증은 OpenAI 049가 더 강하게 해결했다.
- **라이선스**: 이 폴더는 Apache-2.0이다. replay diff가 openai/math(Apache-2.0) 코드에 대한 패치이기 때문이다. 자세한 내용은 [NOTICE](NOTICE)에 있다.
