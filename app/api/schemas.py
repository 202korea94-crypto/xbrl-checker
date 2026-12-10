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
