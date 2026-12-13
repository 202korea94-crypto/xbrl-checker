"""
app/api/schemas.py — 창구로 나가는 데이터의 모양 [⑤ 창구 층, 4-1]

왜 엔진의 모델(Rule, Report)을 그대로 내보내지 않고 따로 정하나?
  - 엔진 모델은 엔진 사정에 맞춰 바뀔 수 있다. 창구의 모양은 '바깥과의 약속'이라 함부로 바뀌면 안 된다
    (n8n·화면이 이 모양을 믿고 쓴다). 둘을 분리해 두면 엔진을 고쳐도 약속은 지킬 수 있다.
  - 바깥에 필요 없는 것은 빼고, 필요한 것은 쓰기 좋게 바꿔 준다 (예: X11 의 계정 1,470개는 목록에선 개수만).
  - FastAPI 가 이 모양으로 /docs 화면(API 설명서)을 자동으로 만든다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    engine_version: str = Field(description="검사 엔진 버전 (결과 재현용)")
    catalog_version: str = Field(description="규칙 목록 버전")
    rules: int = Field(description="불러온 규칙 수")


class RuleSummary(BaseModel):
    """규칙 목록 화면용 — 한 줄 요약."""
    id: str
    name: str
    kind: str = Field(description="equation / sign / continuity / magnitude / range / decimals / nonnegative")
    severity: str
    needs_prior_filing: bool = Field(description="전년도 공시가 있어야 돌아가는 규칙인가 (X05·X09)")
    equations: list[str] = Field(default=[], description="식 규칙의 식 (사람이 읽는 형태)")
    concepts_count: int = Field(0, description="대상 계정 수 (목록은 /rules/{id} 에서)")


class RuleDetail(RuleSummary):
    description: str
    concepts: list[str] = []


class RuleList(BaseModel):
    catalog_version: str
    engine_version: str
    rules: list[RuleSummary]


# ---- 4-2: 검사 요청과 결과 ----
class ValidateRequest(BaseModel):
    corp: str = Field(min_length=1, max_length=40, description="종목코드 6자리(추천), DART 고유번호 8자리 또는 정확한 회사명",
                      examples=["005930"])
    year: int = Field(ge=2015, le=2100, description="사업연도", examples=[2025])
    with_prior: bool = Field(True, description="전년도 공시도 준비해 연속성 규칙(X05·X09)까지 돌릴지")
    refresh: bool = Field(False, description="이미 받은 공시가 있어도 DART 에서 다시 받기 (새 정정공시 확인용)")
    rcept_no: str | None = Field(None, pattern=r"^\d{14}$", examples=["20260701000624"],
                                 description="이 접수번호의 공시만 검사 (정정본 고정). n8n 감시는 반드시 넣는다")


class JobAccepted(BaseModel):
    job_id: str
    status: str
    queued_position: int = Field(description="대기 줄에서 몇 번째 (0 = 이미 진행 중)")
    duplicate: bool = Field(description="같은 요청이 이미 대기·진행 중이라 그 작업을 돌려줬는가")
    check_url: str = Field(description="결과 확인 주소")


class EvidenceOut(BaseModel):
    role: str
    concept: str
    label: str | None
    value: str
    period: str
    context_id: str = Field(description="원본 .xbrl 에서 이 숫자를 찾는 열쇠")
    rcept_no: str = ""
    unit: str = Field("", description="KRW·PURE(비율)·SHARES(주식 수)·USD 등. 빈 값 = 예전 결과(원화로 간주)")


class FindingOut(BaseModel):
    rule_id: str
    rule_name: str
    severity: str
    status: str = Field(description="불일치 또는 판단 불가")
    scope: str
    period_end: str
    equation: str
    pattern: str = ""
    difference: str | None = None
    unit: str = Field("", description="차이·값의 단위 (근거 숫자의 단위)")
    reason: str
    evidence: list[EvidenceOut]


class FilingOut(BaseModel):
    corp_code: str
    corp_name: str
    fiscal_year: int
    rcept_no: str


class ValidationResult(BaseModel):
    filing: FilingOut
    prior_filing: FilingOut | None
    catalog_version: str
    engine_version: str
    summary: dict[str, dict[str, int]] = Field(description="규칙별 일치·불일치·판단 불가 개수")
    skipped_rules: dict[str, str]
    prior_status: str = Field("", description="전년도 공시: 사용 / DART 에 없음 / 받기·읽기 실패 / 요청 안 함 (빈 값 = 예전 결과)")
    findings: list[FindingOut] = Field(description="불일치 — 사람이 볼 것 (등급 오류 → 경고 → 참고 순)")
    undetermined: list[FindingOut] = Field(description="판단 불가 — 필요한 숫자가 없거나 하나로 정해지지 않음")


class JobOut(BaseModel):
    job_id: str
    status: str = Field(description="대기 / 진행 / 완료 / 실패")
    step: str = Field(description="진행 중인 단계: 받기 / 읽기 / 검사")
    queued_position: int
    corp: str
    year: int
    created_at: str
    finished_at: str | None
    error: str | None
    notes: list[str]
    result: ValidationResult | None



# ---- 5-2: 문제의 숫자를 표 모양으로 ----
class TableRowOut(BaseModel):
    concept: str
    label: str
    depth: int = Field(description="들여쓰기 단계 (0 = 그 묶음의 맨 위)")
    value: str | None = Field(description="XBRL 에 입력된 값 (원 단위). 같은 열(같은 context)의 값")
    negated: bool = Field(description="괄호로 보이게 설정된 행 (음수 라벨) — 화면 표시 = 입력값 × -1")
    flagged: bool = Field(description="이 검사 결과의 근거 숫자인가")
    period_start: bool = Field(description="증감표의 '기초' 행")


class TableOut(BaseModel):
    rcept_no: str
    which: str = Field(description="이번 공시 / 전년도 공시")
    role: str
    title: str
    trimmed: bool
    unit: str = Field("", description="이 표 열의 단위 (문제의 숫자와 같은 단위의 값만 보여 줌)")
    note: str = Field("", description="표 선택에 대한 안내 (예: 두 해 공시의 표가 다름)")
    rows: list[TableRowOut]



# ---- 6-1: n8n 자동화용 ----
class NewFiling(BaseModel):
    rcept_no: str
    rcept_dt: str
    corp_code: str
    corp_name: str
    stock_code: str
    report_nm: str
    fiscal_year: int | None = Field(description="보고서 이름의 (2025.12) 에서 읽은 사업연도")
    corrected: bool = Field(description="[기재정정] 공시인가")


class Digest(BaseModel):
    """메일·메신저에 그대로 붙일 요약 — n8n 은 받아서 보내기만 한다 (판단·문장 만들기는 코드에서)."""
    report_id: str
    has_findings: bool
    subject: str
    text: str
    html: str
    ui_url: str
