"""허용오차 테스트 — 반올림으로 설명되는 차이는 일치, 설명 안 되는 차이는 불일치."""

from datetime import date
from decimal import Decimal

import pytest

from app.engine.tolerance import compare, half_width
from app.models import Fact, Period

P = Period(kind="instant", end=date(2025, 12, 31))


def f(value, decimals="-6", unit="KRW") -> Fact:
    return Fact(concept="ifrs-full:X", scope="연결", period=P, unit=unit, decimals=decimals,
                value=str(value), context_id="c")


def test_half_width():
    assert half_width(-6) == Decimal(500000)
    assert half_width(-3) == Decimal(500)
    assert half_width(0) == Decimal("0.5")
    assert half_width(2) == Decimal("0.005")
    assert half_width(None) == 0                    # INF = 정확한 값


def test_rounding_explains_small_gap():
    """XBRL Calc 1.1 설명에 나오는 예: 천 단위 반올림된 4.1 + 6.1 ≠ 10.3 이지만 반올림으로 설명된다."""
    c = compare(f(10300, "-2"), [(f(4100, "-2"), 1), (f(6100, "-2"), 1)])
    assert c.difference == 100 and c.tolerance == 150 and c.consistent


def test_real_gap_is_inconsistent():
    """백만 원 단위 숫자 2개 + 합계: 허용오차는 150만 원. 70조 차이(0-4 오탐 사례)는 당연히 불일치."""
    c = compare(f(257_462_622_000_000), [(f(186_730_498_000_000), 1)])
    assert not c.consistent and c.tolerance == 1_000_000
    assert c.excess == Decimal(70_732_124_000_000) - 1_000_000


def test_boundary_is_inclusive():
    """차이가 허용오차와 정확히 같으면 일치 (범위가 끝점에서 닿음)."""
    assert compare(f(3_000_000), [(f(1_000_000), 1), (f(500_000, "-6"), 1), (f(0), 1)]).tolerance == 2_000_000
    c = compare(f(1_001_500_000), [(f(1_000_000_000), 1)])       # 차이 150만, 허용 100만 → 불일치
    assert not c.consistent
    c = compare(f(1_001_000_000), [(f(1_000_000_000), 1)])       # 차이 100만, 허용 100만 → 일치
    assert c.consistent


def test_negative_weight_still_adds_half_width():
    """빼는 항도 반올림 불확실성은 더해진다."""
    c = compare(f(400_000_000), [(f(1_000_000_000), 1), (f(600_000_000), -1)])
    assert c.expected == 400_000_000 and c.tolerance == 1_500_000 and c.consistent


def test_exact_values_have_no_tolerance():
    c = compare(f(10, None, "SHARES"), [(f(4, None, "SHARES"), 1), (f(5, None, "SHARES"), 1)])
    assert c.tolerance == 0 and not c.consistent           # 정확한 값끼리 1 차이 → 불일치


def test_mixed_units_are_refused():
    with pytest.raises(ValueError, match="단위"):
        compare(f(1), [(f(1, unit="USD"), 1)])
