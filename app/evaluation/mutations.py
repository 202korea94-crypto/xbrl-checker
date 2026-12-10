"""
app/evaluation/mutations.py — 정상 공시에 '현실적인' 태깅 오류를 하나씩 심는다 [④ 측정 층, 3-1]

왜?
  2단계까지는 "맞는 공시를 맞다고 하는가"(오탐 0)만 확인했다.
  이번엔 반대로 "틀린 공시를 틀렸다고 하는가"(탐지율)를 잰다.
  진짜 오류가 있는 공시는 드물고 정답을 모르므로, 정답을 아는 오류를 우리가 직접 심는다.
  → 심은 목록 자체가 정답지다 (어디에 무엇을 바꿨는지 전부 기록).

오류 종류 — 정정공시 분석(다른 대화, FY2025 [기재정정] 100곳 표본)에서 실제로 나온 유형만 골랐다
  단위     : 값 × 1000      (실제: 외화 43,794,000 → 43,794, 비율 34.8 → 0.348 — 10의 거듭제곱 배 오류 10곳)
  부호     : 값 × -1        (실제: 감가상각비·처분·이연법인세부채 등 10곳)
  행바꿈   : 두 칸의 값 교환 (실제: 충당부채 행끼리 값이 뒤바뀜)
  누락     : 칸 삭제         (실제: 칸 삭제·추가 18곳)
  decimals : -6 → 0          (실제: -3 → 0 이 대부분, 5곳) — 값은 그대로, '반올림 자릿수' 표시만 틀림
  오타     : 반올림 자리 바로 위 두 자리 숫자를 맞바꿈 (예: 1,234백만 → 1,243백만) — '소액 차이' 8곳 유형

원칙
  - 원본 Fact 는 frozen 이라 못 바꾼다 → 한 칸만 바뀐 '복사본' FactSet 을 만든다 (원본 파일은 그대로)
  - 오류 하나 = 공시 하나 (여러 개를 섞으면 어떤 오류를 잡았는지 구분이 안 됨)
  - 바꿔도 값이 같아지는 경우(0 의 부호, 같은 값끼리 교환 등)는 '심을 수 없음'으로 건너뛴다 → 정답지 오염 방지
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.models import Fact, FactSet

Kind = Literal["단위", "부호", "행바꿈", "누락", "decimals", "오타"]
KINDS: tuple[Kind, ...] = ("단위", "부호", "행바꿈", "누락", "decimals", "오타")


class Mutation(BaseModel):
    """정답지 한 줄: 어느 칸을 어떻게 바꿨나."""

    model_config = ConfigDict(frozen=True)

    id: str
    kind: Kind
    index: int                       # FactSet.facts 안 위치 (같은 파일이면 항상 같음)
    concept: str
    label: str | None
    scope: str | None
    period: str
    context_id: str                  # 사람이 원본 .xbrl 에서 찾을 수 있게
    before: str                      # 바뀌기 전 (값 또는 decimals)
    after: str
    partner_index: int | None = None  # 행바꿈의 상대 칸
    partner_concept: str | None = None


class NotApplicable(Exception):
    """이 칸에는 이 오류를 심을 수 없음 (바꿔도 값이 같음 등)."""


def _replace(factset: FactSet, changes: dict[int, Fact | None]) -> FactSet:
    """index → 새 Fact (None = 삭제) 를 반영한 복사본."""
    facts = [changes.get(i, f) for i, f in enumerate(factset.facts)]
    return factset.model_copy(update={"facts": [f for f in facts if f is not None]})


def transpose_digits(value: Decimal, decimals: int | None) -> Decimal:
    """반올림 자리 바로 위 두 자리(일의 자리 기준 백만 원이면 백만·천만 자리)를 맞바꾼다.
    예: 1,234,000,000 (decimals -6) → 1,243,000,000. 두 숫자가 같으면 바꿀 수 없음."""
    unit = Decimal(10) ** (-(decimals or 0))          # 반올림 단위 (decimals -6 → 1,000,000)
    n = int(abs(value) // unit)                         # 단위로 나눈 정수 (1234)
    d0, d1 = n % 10, (n // 10) % 10                     # 맨 끝 두 자리 (4, 3)
    if d0 == d1 or n < 10:
        raise NotApplicable("맞바꿀 두 자리가 같거나 한 자리 수")
    swapped = n - d0 - d1 * 10 + d1 + d0 * 10           # 1243
    rest = abs(value) - n * unit                        # 반올림 단위 아래 남은 값 (보통 0)
    out = swapped * unit + rest
    return out if value >= 0 else -out


def apply(factset: FactSet, kind: Kind, index: int, partner: int | None = None) -> tuple[FactSet, Mutation]:
    """index 번째 칸에 kind 오류를 심은 복사본과 정답지 한 줄을 돌려준다."""
    f = factset.facts[index]
    base = dict(kind=kind, index=index, concept=f.concept, label=f.label, scope=f.scope,
                period=str(f.period), context_id=f.context_id)

    if kind == "단위":
        if f.value == 0:
            raise NotApplicable("0 은 1000배 해도 0")
        new = f.model_copy(update={"value": f.value * 1000})
        changes, before, after = {index: new}, f"{f.value:,}", f"{new.value:,}"
    elif kind == "부호":
        if f.value == 0:
            raise NotApplicable("0 은 부호가 없음")
        new = f.model_copy(update={"value": -f.value})
        changes, before, after = {index: new}, f"{f.value:,}", f"{new.value:,}"
    elif kind == "행바꿈":
        if partner is None:
            raise NotApplicable("상대 칸 없음")
        p = factset.facts[partner]
        if p.value == f.value:
            raise NotApplicable("두 칸 값이 같아 바꿔도 그대로")
        changes = {index: f.model_copy(update={"value": p.value}), partner: p.model_copy(update={"value": f.value})}
        before, after = f"{f.value:,} ↔ {p.value:,}", f"{p.value:,} ↔ {f.value:,}"
        base |= dict(partner_index=partner, partner_concept=p.concept)
    elif kind == "누락":
        changes, before, after = {index: None}, f"{f.value:,}", "(칸 없음)"
    elif kind == "decimals":
        if f.decimals != -6:
            raise NotApplicable("decimals 가 -6 인 칸에만 심음")
        changes, before, after = {index: f.model_copy(update={"decimals": -9})}, "-6", "-9"
    elif kind == "오타":
        new = f.model_copy(update={"value": transpose_digits(f.value, f.decimals)})
        changes, before, after = {index: new}, f"{f.value:,}", f"{new.value:,}"
    else:
        raise ValueError(f"모르는 오류 종류: {kind}")

    mid = f"{kind}-{index}" + (f"-{partner}" if partner is not None else "")
    return _replace(factset, changes), Mutation(id=mid, before=before, after=after, **base)
