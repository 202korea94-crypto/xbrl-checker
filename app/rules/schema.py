"""
app/rules/schema.py — 규칙 목록(catalog.yaml)의 모양 [③ 검사 층, 2-1]

규칙 종류 (kind)
  equation    : 왼쪽 = 오른쪽 구성요소의 합 (가중치 ±1). X01~X04
                예) 자산 = 부채 + 자본 / 기말현금(현금흐름표) = 현금및현금성자산(재무상태표)
  sign        : 이 계정들은 음수가 될 수 없다. X06
  continuity  : 올해 공시의 '전기' 숫자 = 작년 공시의 '당기' 숫자. X05 (공시 2개 필요 → 2-5 에서 엔진 구현)
                all_body: true 면 계정 목록 대신 '본문 숫자 전 계정' (X09, 3-1c)
  magnitude   : 원화 금액이 자산총계의 factor 배를 넘으면 이상 (단위 실수 탐지). X07 [3-1c]
  range       : 이 계정들은 min_value~max_value 안에 있어야 한다 (예: 지분율 0~1). X08 [3-1c]
  decimals    : 금액이 스스로 밝힌 반올림 자리(decimals)보다 잘게 적혀 있으면 모순 (예: -6 인데 692,595원). X10 [3-1e]
  nonnegative : 음수로 입력하면 안 되는 계정 목록(XBRL US DQC 0080, IFRS)의 모든 칸 — 차감 계정 조건은 제외. X11 [3-2b]
                목록이 1,400개가 넘어 YAML 대신 파일로 둔다 (concepts_file — 로더가 읽어 concepts 로 채움)

항(Term) 하나 = 숫자 하나를 찾는 조건
  concept : 계정 (접두어:이름)
  weight  : +1 또는 -1 (빼는 항)
  dims    : 연결/별도 외의 조건. 비어 있으면 본문 숫자. 예) 자본변동표의 '지배기업 소유주지분' 열
  period  : current(이번 기말) / prior(1년 전 기말) — 기초 현금 = 전기말 현금 같은 비교용

YAML 에서는 짧게도 쓸 수 있다: "ifrs-full:Liabilities" (가중치 +1), "-ifrs-full:X" (가중치 -1)
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import Scope

CONCEPT_PATTERN = re.compile(r"^[A-Za-z][\w\-]*:[A-Za-z_][\w\-]*$")
RULE_ID_PATTERN = re.compile(r"^X\d{2}$")


def _check_concept(v: str) -> str:
    if not CONCEPT_PATTERN.match(v):
        raise ValueError(f"계정은 '접두어:이름' 형식이어야 합니다: {v!r}")
    return v


class Term(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")      # 모르는 칸(오타)은 에러

    concept: str
    weight: Literal[1, -1] = 1
    dims: dict[str, str] = Field(default_factory=dict)
    period: Literal["current", "prior"] = "current"

    @model_validator(mode="before")
    @classmethod
    def _short_form(cls, v):
        """'ifrs-full:X' / '-ifrs-full:X' 짧은 표기 → {concept, weight}."""
        if isinstance(v, str):
            s = v.strip()
            return {"concept": s[1:].strip(), "weight": -1} if s.startswith("-") else {"concept": s}
        return v

    @field_validator("concept")
    @classmethod
    def _concept(cls, v: str) -> str:
        return _check_concept(v)

    @field_validator("dims")
    @classmethod
    def _dims(cls, v: dict[str, str]) -> dict[str, str]:
        for axis, member in v.items():
            _check_concept(axis), _check_concept(member)
        return v

    @property
    def dims_key(self) -> tuple[tuple[str, str], ...]:
        """Fact.other_dims 와 같은 모양 (정렬된 (축, 값) 목록) — 숫자를 찾을 때 비교용."""
        return tuple(sorted(self.dims.items()))

    def __str__(self) -> str:
        sign = "-" if self.weight == -1 else ""
        dims = "".join(f"[{m.split(':')[1]}]" for m in self.dims.values())
        when = "(전기말)" if self.period == "prior" else ""
        return f"{sign}{self.concept.split(':')[1]}{dims}{when}"


class Equation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    total: Term
    parts: list[Term] = Field(min_length=1)
    # 대체 구성요소 [0.3.1]: 같은 금액을 회사마다 다르게 나눠 태깅할 때 (예: 현금 증감 = 환율효과 전 증감 + 환율효과).
    # parts 로 숫자를 다 못 찾으면 순서대로 시도하고, 처음으로 다 찾은 묶음을 쓴다.
    alt_parts: list[list[Term]] = Field(default_factory=list)
    scopes: list[Scope] = Field(default_factory=lambda: ["연결", "별도"], min_length=1)
    note: str = ""

    @model_validator(mode="after")
    def _not_self_compare(self) -> Equation:
        """합계와 같은 숫자(같은 계정·조건·기간)를 구성요소로 쓰면 항상 맞는 '죽은 검사'가 된다 (2-4).
        XBRL 은 같은 꼬리표·같은 조건이면 표가 달라도 숫자가 하나라서 이런 실수가 쉽다."""
        for group in [self.parts, *self.alt_parts]:
            for p in group:
                if (p.concept, p.dims_key, p.period) == (self.total.concept, self.total.dims_key, self.total.period):
                    raise ValueError(f"자기 자신과 비교하는 식: {self.total} = … {p} …")
        return self

    def formula(self, parts: list[Term]) -> str:
        right = " + ".join(str(p) for p in parts).replace("+ -", "- ")
        return f"{self.total} = {right}"

    def __str__(self) -> str:
        return self.formula(self.parts)


class Rule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    kind: Literal["equation", "sign", "continuity", "magnitude", "range", "decimals", "nonnegative"]
    severity: Literal["오류", "경고", "참고"]
    description: str
    equations: list[Equation] = Field(default_factory=list)     # equation 용
    concepts: list[str] = Field(default_factory=list)           # sign·continuity·range 용
    all_body: bool = False                                      # continuity: 본문 전 계정 (X09)
    factor: Decimal | None = None                               # magnitude: 자산총계의 몇 배부터 이상
    min_value: Decimal | None = None                            # range
    concepts_file: str | None = None                            # nonnegative: 계정 목록 파일 (로더가 concepts 로 바꿈)
    exclude_member_words: list[str] = Field(default_factory=list)   # nonnegative: 이 글자가 들어간 조건(축·구성원)은 제외
    max_value: Decimal | None = None                            # range
    scopes: list[Scope] = Field(default_factory=lambda: ["연결", "별도"], min_length=1)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not RULE_ID_PATTERN.match(v):
            raise ValueError(f"규칙 ID 는 X + 숫자 2자리 (예: X01): {v!r}")
        return v

    @field_validator("concepts")
    @classmethod
    def _concepts(cls, v: list[str]) -> list[str]:
        return [_check_concept(c) for c in v]

    @model_validator(mode="after")
    def _fields_match_kind(self) -> Rule:
        """종류에 맞는 칸이 채워졌는지 — 'equation 인데 식이 없음' 같은 목록 실수를 로딩 때 잡는다."""
        if self.kind == "equation" and (not self.equations or self.concepts):
            raise ValueError(f"{self.id}: equation 규칙은 equations 만 채워야 합니다")
        if self.kind == "nonnegative" and (not self.concepts or self.equations):
            raise ValueError(f"{self.id}: nonnegative 규칙은 concepts(또는 concepts_file)가 필요합니다")
        if self.kind in ("sign", "range") and (not self.concepts or self.equations):
            raise ValueError(f"{self.id}: {self.kind} 규칙은 concepts 만 채워야 합니다")
        if self.kind == "continuity" and (self.equations or bool(self.concepts) == self.all_body):
            raise ValueError(f"{self.id}: continuity 규칙은 concepts 또는 all_body: true 중 하나만")
        if self.kind == "magnitude" and (self.factor is None or self.factor <= 0 or self.concepts or self.equations):
            raise ValueError(f"{self.id}: magnitude 규칙은 factor(양수)만 채워야 합니다")
        if self.kind == "decimals" and (self.concepts or self.equations):
            raise ValueError(f"{self.id}: decimals 규칙은 모든 금액 칸에 적용 — concepts·equations 를 비워야 합니다")
        if self.kind == "range" and (self.min_value is None or self.max_value is None or self.min_value > self.max_value):
            raise ValueError(f"{self.id}: range 규칙은 min_value ≤ max_value 가 필요합니다")
        return self

    def all_concepts(self) -> set[str]:
        out = set(self.concepts)
        for eq in self.equations:
            out |= {eq.total.concept, *(p.concept for g in [eq.parts, *eq.alt_parts] for p in g)}
        return out
