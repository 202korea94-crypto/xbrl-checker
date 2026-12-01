"""모델 테스트 — 올바른 값은 담기고, 잘못된 값은 담기는 순간 거절되는지."""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.models import Fact, FactSet, FilingRef, Period

Y2025 = Period(kind="instant", end=date(2025, 12, 31))


def fact(**kw) -> Fact:
    base = dict(concept="ifrs-full:Assets", label="자산", scope="연결", period=Y2025, unit="KRW",
                decimals="-6", value="566942110000000", context_id="c1")
    base.update(kw)
    return Fact(**base)


def test_raw_strings_are_converted():
    """XBRL 원본은 전부 글자 → 숫자·Decimal 로 바뀌어 담긴다."""
    f = fact()
    assert f.decimals == -6 and f.value == Decimal("566942110000000")
    assert fact(decimals="INF").decimals is None                 # 정확한 값
    assert str(f) == "자산 [연결 2025-12-31] 566,942,110,000,000 KRW, 반올림 -6"


def test_decimal_keeps_exact_sum():
    """float 이면 큰 금액 합에 오차가 생길 수 있다. Decimal 은 정확하다."""
    a, b = fact(value="130621773000000"), fact(value="436320337000000")
    assert a.value + b.value == Decimal("566942110000000")


@pytest.mark.parametrize("bad", [
    dict(decimals="abc"),                       # 반올림 자릿수 오타
    dict(scope="합산"),                          # 연결/별도가 아님
    dict(value="NaN"),                          # 숫자가 아님
    dict(concept="Assets"),                     # 접두어 없음
])
def test_bad_values_are_rejected(bad):
    with pytest.raises(ValidationError):
        fact(**bad)


def test_period_rules():
    Period(kind="duration", start=date(2025, 1, 1), end=date(2025, 12, 31))
    with pytest.raises(ValidationError):
        Period(kind="duration", start=date(2025, 12, 31), end=date(2025, 1, 1))     # 시작 > 끝
    with pytest.raises(ValidationError):
        Period(kind="duration", end=date(2025, 12, 31))                             # 시작 없음
    with pytest.raises(ValidationError):
        Period(kind="instant", start=date(2025, 1, 1), end=date(2025, 12, 31))      # 시점인데 시작 있음


def test_fact_cannot_be_changed():
    """엔진이 실수로 원본 숫자를 고치지 못하게 (frozen)."""
    f = fact()
    with pytest.raises(ValidationError):
        f.value = Decimal(0)


def test_source_and_body():
    assert fact().source == "IFRS 표준"
    assert fact(concept="dart:ShortTermOtherReceivablesNet").source == "금감원 표준"
    assert fact(concept="entity00126380:SomethingMember").source == "회사 확장"
    assert fact().is_statement_body
    assert not fact(other_dims=(("ifrs-full:ClassesOfAssetsAxis", "ifrs-full:LandMember"),)).is_statement_body
    assert not fact(scope=None).is_statement_body


def test_factset_find():
    fs = FactSet(
        filing=FilingRef(corp_code="00126380", corp_name="삼성전자", fiscal_year=2025,
                         rcept_no="20260310002820", sha256="a" * 64),
        facts=[fact(), fact(scope="별도", value="358902051000000"),
               fact(period=Period(kind="instant", end=date(2024, 12, 31)), value="514531948000000"),
               fact(other_dims=(("x:Axis", "x:Member"),), value="1")])
    assert [f.value for f in fs.find("ifrs-full:Assets", "연결", date(2025, 12, 31))] == [Decimal("566942110000000")]
    assert len(fs.find("ifrs-full:Assets", "별도")) == 1
    assert len(fs.find("ifrs-full:Assets", body_only=False)) == 4      # 주석 세부 숫자까지
