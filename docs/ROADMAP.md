# ROADMAP — 지금 어디까지 왔나

```
 ① 받기        ② 읽기             ③ 검사            ④ 측정        ⑤ 창구
 DART 원본 ──▶ Arelle → Fact ──▶ 규칙 엔진 ──────▶ 정답지 대비 ──▶ FastAPI
 (scripts)    (sources, models)  (rules, engine)   (tests)        (api)
   0단계          1단계              2단계             3단계          4단계
                                                          ▶ 5단계: 주석·AI 태깅 추천
                                                          ▶ 6단계: 화면
```

구간마다: **현재 위치 → 목표 → 만드는 파일과 이유 → 완료 기준**. 완료 기준을 통과해야 다음 구간으로.

## 0단계 — 준비와 탐색
- [x] **0-1** 저장소·가상환경·폴더 뼈대, `.env`, 설정 읽기(`app/settings.py`)
      완료 기준: `python -m app.settings` → "DART 키: 설정됨", 테스트 통과, GitHub 업로드
- [x] **0-2** DART에서 XBRL 원본 받기 — 삼성전자 2025 사업보고서 (접수번호 20260310002820, 7개 파일)
- [x] **0-3** zip 구조 이해 — `scripts/inspect_zip.py`, 정리: `docs/XBRL_PRIMER.md`
- [x] **0-4** Arelle 시험 운전 — 통과 (사용자 PC): 택소노미 IOerror 0, 값 5,534 전부 계정 정의 찾음, 한글 라벨 표시
      덤: Arelle 계산 검증 불일치 37건 → 직접 재현(33건) 결과 **전부 연결/별도 공식-숫자 불일치(오탐)**, 짝이 맞는 경우 0건

## 1단계 — 읽기 (원본 → 표준 형식)
- [x] 1-1 Pydantic 모델 `app/models.py`: `Period`, `Fact`(scope·decimals·other_dims), `FilingRef`, `FactSet`
      완료 기준: 잘못된 값이 담기는 순간 거절됨 (테스트 10개)
- [x] 1-2 Arelle 결과 → `Fact` — `app/sources/arelle_loader.py`. 삼성전자 2025: 숫자 4,869 / 본문 후보 988 모두 0-3 직접 집계와 일치, 빠진 숫자 0 (글자 값 665만 제외)
      출처: IFRS 표준 3,510 · 금감원 표준 692 · 회사 확장 667 / scope 없음 5개(본문 검사 제외)
- [x] 1-3 변환 결과 저장 — `app/sources/fact_store.py`, `scripts/build_facts.py`. 사용자 PC: 4,869개 왕복 동일, 두 번째 실행은 Arelle 없이 즉시
- [x] 1-4 테스트 — 1-2(가짜 Arelle 객체로 변환 규칙)·1-3(실제 데이터 왕복 검사)에 합쳐 완료

## 2단계 — 검사 (규칙 엔진)
- [x] 2-1 규칙 목록 `app/rules/catalog.yaml` + 모양 `schema.py` + 로더 `loader.py` — X03·X04 를 XBRL 기준으로 재정의
- [x] 2-2 허용오차 `app/engine/tolerance.py` — 범위 겹침: |합계 − 구성요소 합| ≤ 합계 반폭 + Σ 구성요소 반폭
- [x] 2-3 엔진 본체 `app/engine/checks.py`·`results.py`, 실행 `scripts/check.py` — 삼성전자 X01~X04: 일치 46, 불일치 0, 판단 불가 2(2022년 말 숫자 없음)
- [x] 2-4 X03·X04 결과 검증 — 자기비교 금지 + 민감도 검사(`sensitivity.py`): 삼성전자 근거 119개 모두 살아 있음
- [x] 2-5 X05 전기 연속성 — 삼성전자 2025↔2024 공시: 24건 모두 일치 (시점 4계정×2scope×2년 + 기간 2계정×2scope×2년), 재작성 없음
      민감도 검사: 일치 70건 근거 167개 모두 살아 있음
      개선 후보: X04 '기초 = 전기말'에서 전기말 숫자를 전기 공시에서도 찾기 → 2023년 판단 불가 2건 해소 가능
- [x] 2-6 X06 부호 — `check_sign()`. 삼성전자 2025: 66건(11계정×2scope×3년) 모두 일치
      실측: 본문 음수 계정 37개가 모두 정상 (현금유출, 이연법인세부채(자산)·순확정급여부채(자산) 같은 순액 계정, 2023 별도 영업손실 등)
      → 부호 규칙은 '성격상 음수 불가' 계정으로 좁게 유지
- [x] 2-7 Arelle 과 비교 — `scripts/compare_arelle.py`, 기록: `docs/EXPERIMENT_LOG.md` E1
      Arelle 37건 = 연결/별도 섞임 33 + 본문 아닌 숫자 2 + 둘 다 2, 진짜 후보 0 / 우리 엔진 불일치 0
      정정: 0-4 의 "짝 맞으면 0건"은 본문 숫자 기준. 두 번째 오탐 원인('보고금액' 조건 숫자) 발견

## 3단계 — 측정
- [ ] 3-1 오류 심기 → 정답지
- [ ] 3-2 여러 회사 실행, 찾은 수·오탐 분석 → `EXPERIMENT_LOG.md`

## 4단계 — 창구 (FastAPI)
- [ ] 4-1 `/health`, `/rules`
- [ ] 4-2 `/validate` (Arelle은 한 프로세스에 한 세션 → 요청을 줄 세워 처리)
- [ ] 4-3 `/reports/{id}` 와 결과 저장

## 5단계 이후 — 4단계를 마친 뒤 다시 잘게 쪼갬
- 주석 ↔ 본문 대사, 감사보고서 ↔ XBRL 대사, AI 태깅 추천 + Python 검증, 화면
