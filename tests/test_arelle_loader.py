"""Arelle → Fact 변환 테스트 — Arelle 객체를 흉내 낸 가짜 객체로, 인터넷·택소노미 없이 변환 규칙만 검사한다."""

import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from app.sources.arelle_loader import (CS_AXIS, LoadReport, convert, filing_ref_from_manifest, period_of,
                                       scope_and_dims)


# ---- Arelle 객체 흉내 ----
def period(**parts):
    """<xbrli:period> 아래 자식들 (instant / startDate / endDate)."""
    return NS(iterchildren=lambda: [NS(localName=k, textValue=v) for k, v in parts.items()])


def dim(member):
    return NS(isExplicit=True, memberQname=member)


def context(period_el, **dims):
    return NS(period=period_el, qnameDims={axis: dim(member) for axis, member in dims.items()})


CONSOL = {CS_AXIS: "ifrs-full:ConsolidatedMember"}


def arelle_fact(value="566942110000000", qname="ifrs-full:Assets", decimals="-6", numeric=True, nil=False,
                concept=True, ctx=None):
    return NS(qname=qname, value=value, decimals=decimals, unitID="KRW", contextID="c1",
              isNumeric=numeric, isNil=nil,
              concept=NS(label=lambda lang: "자산") if concept else None,
              context=ctx or context(period(instant="2025-12-31"), **CONSOL))


# ---- 기간: 다음 날 0시 함정 ----
def test_period_uses_original_dates_not_next_midnight():
    """Arelle 의 endDatetime 은 2025-01-01 00:00 처럼 다음 날을 주지만, 우리는 원본 날짜(2024-12-31)를 써야 한다."""
    ctx = context(period(startDate="2024-01-01", endDate="2024-12-31"))
    ctx.endDatetime = "2025-01-01T00:00"                       # 함정: 쓰면 안 되는 값
    p = period_of(ctx)
    assert (p.kind, p.start, p.end) == ("duration", date(2024, 1, 1), date(2024, 12, 31))
    assert period_of(context(period(instant="2025-12-31"))).end == date(2025, 12, 31)


def test_forever_period_is_rejected():
    with pytest.raises(ValueError):
        period_of(context(period(forever="")))


# ---- 조건(차원): 연결/별도 vs 나머지 ----
def test_scope_and_other_dims():
    ctx = context(period(instant="2025-12-31"), **{CS_AXIS: "ifrs-full:SeparateMember",
                                                    "ifrs-full:ClassesOfAssetsAxis": "ifrs-full:LandMember"})
    assert scope_and_dims(ctx) == ("별도", (("ifrs-full:ClassesOfAssetsAxis", "ifrs-full:LandMember"),))
    assert scope_and_dims(context(period(instant="2025-12-31"))) == (None, ())      # 조건 없음


# ---- 변환과 '빠진 이유' 기록 ----
def test_convert_keeps_numbers_and_explains_skips():
    report = LoadReport()
    facts = convert([
        arelle_fact(),                                          # 정상
        arelle_fact(numeric=False, qname="ifrs-full:DescriptionOfCommitments"),
        arelle_fact(nil=True),
        arelle_fact(concept=False, qname="dart:Unknown"),       # 택소노미 누락
        arelle_fact(decimals="abc"),                            # 형식 오류 → Pydantic 이 거절
    ], report)
    assert len(facts) == 1 and report.converted == 1
    f = facts[0]
    assert (f.concept, f.label, f.scope, f.decimals, f.value) == (
        "ifrs-full:Assets", "자산", "연결", -6, Decimal("566942110000000"))
    assert f.is_statement_body
    assert (report.facts_total, report.numeric_total) == (5, 4)
    assert dict(report.skipped) == {"글자 값(숫자 아님)": 1, "빈 값(nil)": 1,
                                    "계정 정의 없음(택소노미 누락?)": 1, "형식 오류": 1}
    assert "abc" in report.skipped_examples["형식 오류"]


# ---- 출처 ----
def test_filing_ref_from_manifest(tmp_path):
    z = tmp_path / "00126380_2025_20260310002820.zip"
    z.write_bytes(b"PK")
    z.with_suffix(".json").write_text(json.dumps({
        "corp": {"corp_code": "00126380", "corp_name": "삼성전자"}, "fiscal_year": 2025,
        "filing": {"rcept_no": "20260310002820"}, "sha256": "9" * 64}), encoding="utf-8")
    ref = filing_ref_from_manifest(z)
    assert (ref.corp_name, ref.rcept_no, ref.fiscal_year) == ("삼성전자", "20260310002820", 2025)


def test_zip_without_manifest_is_refused(tmp_path):
    """출처를 모르는 zip 은 읽지 않는다 — 모든 결과를 원본까지 추적하기 위해."""
    z = tmp_path / "unknown.zip"
    z.write_bytes(b"PK")
    with pytest.raises(FileNotFoundError):
        filing_ref_from_manifest(z)
