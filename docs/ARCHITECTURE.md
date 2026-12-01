# ARCHITECTURE — 구조와 설계 결정

## 1. 문제 정의
| 항목 | 내용 |
|---|---|
| 사용자 | 고객사 XBRL 공시의 적정성을 검토하는 담당자 (회계법인 XBRL 자문 조직, 회사 공시 담당자) — 제출 전 품질 점검 |
| 입력 | DART에 공시된 XBRL 원본 (회사·연도·보고서로 지정) |
| 출력 | 검증 리포트: 발견사항마다 규칙 ID, 심각도, 기대값, 실제값, 차이, 허용오차, 근거 숫자와 위치 |
| 성공 기준 | ① 실제 공시에 심은 오류를 모두 찾음 ② 깨끗한 공시의 오탐은 하나하나 설명 가능 ③ 같은 입력 → 항상 같은 결과 |
| AI 역할 | 1단계 검증에는 없음. 2단계 주석 태깅 추천에만, 결과는 Python이 재검증 |

## 2. 층 구조 — 데이터는 한 방향으로만 흐른다
```
[사용자 PC] DART ─▶ data/raw/ (원본 그대로)
                       │
           sources/  원본 → Fact 목록 (Arelle 사용)        ← 원본 형식이 바뀌어도 여기만 수정
                       │   Fact (Pydantic)
           engine/   규칙 실행 (rules/catalog.yaml)         ← AI 없음, 재수행 가능
                       │   Finding (Pydantic)
           api/      FastAPI: /validate, /reports, /rules   ← 화면·엑셀·다른 시스템이 같은 창구 사용
```
- 위층은 아래층을 모른다: 엔진은 Arelle을 모르고 `Fact`만 안다. API는 엔진 내부를 모르고 함수 하나만 부른다.
- 층 사이에 오가는 모양은 모두 Pydantic 모델 (`app/models.py`) — 어긋나면 바로 명확한 에러.

## 3. 폴더 (계획 — 해당 단계에서 생김)
```
app/
  settings.py     설정·비밀값 (0-1)
  models.py       Fact, Rule, Finding, Report (1-1)
  sources/        DART 받기, Arelle → Fact (0-2, 1-2)
  rules/          catalog.yaml, loader.py (2-1)
  engine/         tolerance.py, checks.py (2-2~)
  api/            main.py, routes.py (4-1~)
scripts/          fetch.py 등 사용자 PC에서 돌리는 명령
tests/            fixtures/, inject.py(오류 심기), test_*.py
docs/             ROADMAP, ARCHITECTURE, RULES, EXPERIMENT_LOG
```

## 4. 설계 결정 기록
| 날짜 | 결정 | 이유 |
|---|---|---|
| 2026-12-01 | 주 사용자 = 공시 적정성 검토 담당자 | 회계법인 XBRL 자문 조직의 실제 업무(태깅 검토·공시 적정성 검토)와 직접 연결. 감사인 관점은 JET에서 다룸 |
| 2026-12-01 | 데이터 원천 = **XBRL 원본 + Arelle** (DART 가공 JSON 아님) | 택소노미의 계산 관계·반올림 자릿수(decimals)·차원을 그대로 쓸 수 있음. 초반 난도는 높지만 0-4에서 먼저 확인 |
| 2026-12-01 | 검증 규칙은 코드가 아니라 **데이터(YAML 목록)** | 규칙 추가·수정·공개가 쉽고, 미국 DQC 규칙처럼 규칙별 ID·버전·테스트 관리 |
| 2026-12-01 | 금액은 `Decimal` (float 아님) | 회계 숫자는 오차 없이 계산해야 하므로 |
| 2026-12-01 | 허용오차를 처음부터 핵심 기능으로 | 공시 숫자는 반올림돼 있어 단순 합계 비교는 오탐이 많음 (XBRL Calculations 1.1이 다루는 문제) |
| 2026-12-01 | 기능은 **API로 노출** | 화면·엑셀·고객 시스템이 같은 창구를 쓰고, 내부를 바꿔도 쓰는 쪽은 그대로 |
| 2026-12-01 | 첫 규칙 X01~X06, 진행하며 수정 | 작게 시작해 실제 공시로 검증하며 보완 |
| 2026-12-01 | 비밀값은 `.env` + `SecretStr` | 키가 저장소·화면·로그에 새지 않게 |
