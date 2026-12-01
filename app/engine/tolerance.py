"""
app/engine/tolerance.py — 반올림 허용오차 [③ 검사 층, 2-2]

생각
  공시 숫자는 반올림된 값이다. decimals=-6 이면 '백만 원 자리에서 반올림' →
  보고된 값 v 의 실제 값은 [v - 50만, v + 50만] 범위 어딘가. (decimals=None(INF) 은 정확한 값 → 범위 0)

  그래서 '합계 = 구성요소 합'을 점끼리 비교하지 않고 범위끼리 비교한다:
    합계의 범위와 (구성요소 범위들을 더한) 범위가 겹치면 → 반올림으로 설명 가능 = 일치
    겹치지 않으면 → 반올림으로 설명 안 됨 = 불일치

  겹침 조건을 식으로 쓰면
    |합계 − 구성요소 합|  ≤  합계의 반폭 + Σ 구성요소 반폭      (가중치 −1 인 항도 반폭은 더한다)

  국제 기준 XBRL Calculations 1.1 (round-to-nearest) 과 같은 생각이다.
  다만 Calc 1.1 은 구성요소 합의 범위를 합계의 자릿수로 다시 반올림한 뒤 비교하므로 경계에서 결과가 조금 다를 수 있다
  (0-4: Arelle 37건 vs 직접 재현 33건의 차이 원인 후보 — 2-7 에서 비교).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.models import Fact


def half_width(decimals: int | None) -> Decimal:
    """반올림 반폭: decimals=-6 → 500,000 / -3 → 500 / 2 → 0.005 / None(INF) → 0."""
    if decimals is None:
        return Decimal(0)
    return Decimal(5).scaleb(-decimals - 1)          # 0.5 × 10^(-decimals)


@dataclass(frozen=True)
class Comparison:
    actual: Decimal          # 보고된 합계 (왼쪽)
    expected: Decimal        # 구성요소로 계산한 합 (오른쪽)
    difference: Decimal      # actual − expected
    tolerance: Decimal       # 이 차이까지는 반올림으로 설명됨
    consistent: bool

    @property
    def excess(self) -> Decimal:
        """허용오차를 넘은 만큼 (일치면 0)."""
        return max(abs(self.difference) - self.tolerance, Decimal(0))


def compare(total: Fact, parts: list[tuple[Fact, int]]) -> Comparison:
    """total = Σ weight × part 가 반올림 범위 안에서 맞는지.
    parts: (숫자, 가중치 ±1) 목록. 단위가 섞여 있으면 비교할 수 없으므로 거절한다."""
    if not parts:
        raise ValueError("구성요소가 없습니다")
    units = {total.unit, *(f.unit for f, _ in parts)}
    if len(units) > 1:
        raise ValueError(f"단위가 섞여 있어 더할 수 없습니다: {sorted(units)}")
    expected = sum((f.value * w for f, w in parts), Decimal(0))
    tolerance = half_width(total.decimals) + sum((half_width(f.decimals) for f, _ in parts), Decimal(0))
    difference = total.value - expected
    return Comparison(actual=total.value, expected=expected, difference=difference,
                      tolerance=tolerance, consistent=abs(difference) <= tolerance)
