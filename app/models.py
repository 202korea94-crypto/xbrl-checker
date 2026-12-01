"""
app/models.py — 층과 층 사이를 오가는 데이터의 모양 [1-1]

왜 모델부터 만드나?
  ② 읽기(Arelle → Fact)와 ③ 검사(규칙 엔진)는 서로를 모르고 이 모양만 안다.
  모양이 여기 한 곳에 고정돼 있으면, 읽기 쪽을 바꿔도 엔진은 그대로 돌아간다.
  그리고 Pydantic 이 값이 들어오는 순간 검사하므로, 이상한 값이 엔진까지 흘러가지 않는다.

칸을 정한 근거 (0-3, 0-4 실측)
  - scope(연결/별도): DART 는 연결/별도를 '조건(차원)'으로 붙인다. 합계 검사는 같은 scope 끼리만 (0-4 오탐 원인).
  - decimals: 숫자 4,869개 중 4,524개가 -6(백만 원 반올림). 허용오차 계산(2-2)의 재료.
  - other_dims: 연결/별도 외의 조건. 비어 있으면 재무제표 본문 숫자, 있으면 대부분 주석 세부 표.
  - value 는 Decimal: 566,942,110,000,000 같은 큰 금액을 오차 없이 더하기 위해 (float 는 오차가 생김).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Scope = Literal["연결", "별도"]

# 계정 이름 앞부분(접두어)으로 누가 만든 계정인지 구분 — 확장 계정 남용 검토(5단계)의 재료
SOURCE_BY_PREFIX = {"ifrs-full": "IFRS 표준", "dart": "금감원 표준", "dart-gcd": "금감원 표준"}


class Period(BaseModel):
    """기간. 재무상태표 숫자는 '시점'(instant), 손익·현금흐름 숫자는 '기간'(duration)."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["instant", "duration"]
    start: date | None = None          # duration 일 때만
    end: date                          # instant 는 그 시점, duration 은 마지막 날

    @model_validator(mode="after")
    def _check(self) -> Period:
        if self.kind == "instant" and self.start is not None:
            raise ValueError("시점(instant) 기간에는 시작일이 없어야 합니다")
        if self.kind == "duration":
            if self.start is None:
                raise ValueError("기간(duration)에는 시작일이 필요합니다")
            if self.start > self.end:
                raise ValueError(f"시작일({self.start})이 종료일({self.end})보다 늦습니다")
        return self

    def __str__(self) -> str:
        return str(self.end) if self.kind == "instant" else f"{self.start}~{self.end}"


class Fact(BaseModel):
    """숫자 하나 = 공시 표의 한 칸. 한 번 만들면 바꿀 수 없다(frozen) → 엔진이 실수로 원본 값을 고치지 못함."""

    model_config = ConfigDict(frozen=True)

    concept: str = Field(description="계정 (접두어:이름), 예: ifrs-full:Assets")
    label: str | None = Field(default=None, description="한글 이름, 예: 자산")
    scope: Scope | None = Field(description="연결/별도. 둘 다 아니면 None (예: 회사 정보성 값)")
    other_dims: tuple[tuple[str, str], ...] = Field(default=(), description="연결/별도 외의 조건 (축, 값)")
    period: Period
    unit: str = Field(description="KRW, USD, SHARES, PURE, KRWEPS …")
    decimals: int | None = Field(description="반올림 자릿수. -6 = 백만 원 단위. None = 정확한 값(INF)")
    value: Decimal
    context_id: str = Field(description="원본 .xbrl 의 contextRef — 사람이 원본에서 다시 찾을 수 있게")

    @field_validator("decimals", mode="before")
    @classmethod
    def _decimals(cls, v):
        """XBRL 원본에는 '-6', 'INF' 처럼 글자로 적혀 있다 → 숫자 또는 None 으로."""
        if v is None or (isinstance(v, str) and v.strip().upper() == "INF"):
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            raise ValueError(f"decimals 는 정수 또는 INF 여야 합니다: {v!r}") from None

    @field_validator("value")
    @classmethod
    def _finite(cls, v: Decimal) -> Decimal:
        if not v.is_finite():
            raise ValueError(f"값이 숫자가 아닙니다: {v}")
        return v

    @field_validator("concept")
    @classmethod
    def _qualified(cls, v: str) -> str:
        if ":" not in v:
            raise ValueError(f"계정은 '접두어:이름' 형식이어야 합니다: {v!r}")
        return v

    # ---- 엔진이 자주 묻는 것들 ----
    @property
    def prefix(self) -> str:
        return self.concept.split(":", 1)[0]

    @property
    def name(self) -> str:
        return self.concept.split(":", 1)[1]

    @property
    def source(self) -> str:
        """누가 만든 계정인가: IFRS 표준 / 금감원 표준 / 회사 확장."""
        return SOURCE_BY_PREFIX.get(self.prefix, "회사 확장" if self.prefix.startswith("entity") else "기타")

    @property
    def is_statement_body(self) -> bool:
        """재무제표 본문 후보 = 연결/별도 조건만 있고 다른 조건은 없음 (0-3 발견 1)."""
        return self.scope is not None and not self.other_dims

    def __str__(self) -> str:
        scale = "" if self.decimals is None else f", 반올림 {self.decimals}"
        return f"{self.label or self.concept} [{self.scope or '-'} {self.period}] {self.value:,} {self.unit}{scale}"


class FilingRef(BaseModel):
    """이 숫자들이 어느 공시에서 왔나 — 모든 결과를 원본까지 추적하기 위해 (0-2 의 기록과 같은 정보)."""

    model_config = ConfigDict(frozen=True)

    corp_code: str
    corp_name: str
    fiscal_year: int
    rcept_no: str
    sha256: str = Field(min_length=64, max_length=64, description="원본 zip 의 지문")


class FactSet(BaseModel):
    """공시 하나에서 읽은 숫자 전체 + 출처. ② 읽기 층이 만들어 ③ 검사 층에 넘기는 단위."""

    filing: FilingRef
    facts: list[Fact]

    def find(self, concept: str, scope: Scope | None = None, end: date | None = None,
             body_only: bool = True) -> list[Fact]:
        """조건에 맞는 숫자 찾기. 엔진의 규칙들이 '연결 2025-12-31 자산총계' 같은 숫자를 꺼낼 때 쓴다."""
        return [f for f in self.facts
                if f.concept == concept
                and (scope is None or f.scope == scope)
                and (end is None or f.period.end == end)
                and (not body_only or f.is_statement_body)]
