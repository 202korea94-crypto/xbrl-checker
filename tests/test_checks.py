"""엔진 테스트 — 작은 가짜 공시로: 맞는 건 일치, 틀린 건 불일치, 못 찾으면 판단 불가 (임의로 넘기지 않음)."""

from datetime import date

from app.engine.checks import run
from app.models import Fact, FactSet, FilingRef, Period
from app.rules.loader import Catalog
from app.rules.schema import Rule

E25, E24 = date(2025, 12, 31), date(2024, 12, 31)
EQUITY_AXIS = "ifrs-full:ComponentsOfEquityAxis"


def inst(end):
    return Period(kind="instant", end=end)


def year(y, start_month=1):
    return Period(kind="duration", start=date(y, start_month, 1), end=date(y, 12, 31))


def fact(name, value, scope="연결", period=None, dims=(), unit="KRW", decimals="-6"):
    return Fact(concept=name if ":" in name else f"ifrs-full:{name}", scope=scope, period=period or inst(E25),
                other_dims=dims, unit=unit, decimals=decimals, value=str(value), context_id=f"{name}-{scope}")


def factset(*facts):
    return FactSet(filing=FilingRef(corp_code="1", corp_name="테스트", fiscal_year=2025, rcept_no="1", sha256="0" * 64),
                   facts=list(facts))


def catalog(*rules):
    return Catalog(version="test", rules=[Rule.model_validate(r) for r in rules])


X01 = dict(id="X01", name="등식", kind="equation", severity="오류", description="d",
           equations=[{"total": "ifrs-full:Assets", "parts": ["ifrs-full:Liabilities", "ifrs-full:Equity"]}])

M = 1_000_000


def test_consistent_and_inconsistent():
    rep = run(catalog(X01), factset(
        fact("Assets", 300 * M), fact("Liabilities", 100 * M), fact("Equity", 200 * M),          # 연결: 맞음
        fact("Assets", 300 * M, "별도"), fact("Liabilities", 100 * M, "별도"), fact("Equity", 150 * M, "별도"),  # 별도: 50M 틀림
    ))
    by_scope = {r.scope: r for r in rep.results}
    assert by_scope["연결"].status == "일치"
    bad = by_scope["별도"]
    assert bad.status == "불일치" and bad.difference == 50 * M and bad.tolerance == 1_500_000
    assert [e.concept for e in bad.evidence] == ["ifrs-full:Assets", "ifrs-full:Liabilities", "ifrs-full:Equity"]
    assert rep.findings == [bad] and "허용오차" in bad.reason


def test_scopes_are_never_mixed():
    """연결 합계에 별도 구성요소를 끌어다 쓰지 않는다 (0-4 오탐의 교훈) → 연결 쪽은 판단 불가."""
    rep = run(catalog(X01), factset(fact("Assets", 300 * M),
                                     fact("Liabilities", 100 * M, "별도"), fact("Equity", 200 * M, "별도")))
    r = rep.results[0]
    assert r.scope == "연결" and r.status == "판단 불가" and "Liabilities (연결" in r.reason


def test_missing_part_is_not_treated_as_zero():
    rep = run(catalog(X01), factset(fact("Assets", 100 * M), fact("Liabilities", 100 * M)))   # 자본 없음
    assert rep.results[0].status == "판단 불가" and "Equity" in rep.results[0].reason


def test_each_period_end_is_checked():
    rep = run(catalog(X01), factset(
        fact("Assets", 3 * M), fact("Liabilities", 1 * M), fact("Equity", 2 * M),
        fact("Assets", 9 * M, period=inst(E24)), fact("Liabilities", 1 * M, period=inst(E24)),
        fact("Equity", 2 * M, period=inst(E24))))
    assert {(r.period_end, r.status) for r in rep.results} == {(E25, "일치"), (E24, "불일치")}


def test_dims_must_match_exactly():
    """자본변동표 '지배기업 소유주지분' 열의 숫자만 쓰고, 다른 열(이익잉여금 등)은 쓰지 않는다."""
    rule = dict(id="X03", name="귀속", kind="equation", severity="오류", description="d", equations=[{
        "scopes": ["연결"],
        "total": {"concept": "ifrs-full:ProfitLoss",
                  "dims": {EQUITY_AXIS: "ifrs-full:EquityAttributableToOwnersOfParentMember"}},
        "parts": ["ifrs-full:ProfitLossAttributableToOwnersOfParent"]}])
    owners = ((EQUITY_AXIS, "ifrs-full:EquityAttributableToOwnersOfParentMember"),)
    retained = ((EQUITY_AXIS, "ifrs-full:RetainedEarningsMember"),)
    rep = run(catalog(rule), factset(
        fact("ProfitLoss", 44 * M, period=year(2025), dims=owners),
        fact("ProfitLoss", 99 * M, period=year(2025), dims=retained),          # 다른 열 — 합계 후보 아님
        fact("ProfitLoss", 45 * M, period=year(2025)),                         # 본문 — 합계 후보 아님
        fact("ProfitLossAttributableToOwnersOfParent", 44 * M, period=year(2025))))
    assert [(r.status, r.actual) for r in rep.results] == [("일치", 44 * M)]


def test_prior_period_term():
    """기초현금(올해) = 전기말 재무상태표 현금."""
    rule = dict(id="X04", name="현금", kind="equation", severity="오류", description="d", equations=[{
        "total": "dart:CashAndCashEquivalentsAtBeginningOfPeriodCf",
        "parts": [{"concept": "ifrs-full:CashAndCashEquivalents", "period": "prior"}]}])
    rep = run(catalog(rule), factset(
        fact("dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", 53 * M),
        fact("CashAndCashEquivalents", 53 * M, period=inst(E24)),
        fact("CashAndCashEquivalents", 57 * M)))                                # 당기말 — 쓰지 않음
    r = [x for x in rep.results if x.scope == "연결"][0]
    assert r.status == "일치" and r.evidence[1].period == "2024-12-31"


def test_ambiguous_candidates_are_not_guessed():
    """같은 조건의 후보가 둘인데 값이 다르면 임의로 고르지 않는다."""
    rep = run(catalog(X01), factset(fact("Assets", 3 * M), fact("Liabilities", 1 * M),
                                     fact("Equity", 2 * M), fact("Equity", 5 * M, period=year(2025))))
    assert rep.results[0].status == "판단 불가" and "후보가 여럿" in rep.results[0].reason


def test_same_start_duration_preferred():
    """같은 기말에 1년치와 3개월치가 있으면 합계와 시작일이 같은 1년치를 쓴다."""
    rule = dict(id="X03", name="귀속", kind="equation", severity="오류", description="d", equations=[{
        "scopes": ["연결"], "total": "ifrs-full:ProfitLoss", "parts": ["ifrs-full:ProfitLossAttributableToOwnersOfParent"]}])
    rep = run(catalog(rule), factset(
        fact("ProfitLoss", 40 * M, period=year(2025)),
        fact("ProfitLossAttributableToOwnersOfParent", 40 * M, period=year(2025)),
        fact("ProfitLossAttributableToOwnersOfParent", 9 * M, period=year(2025, start_month=10))))
    assert rep.results[0].status == "일치"


def test_unimplemented_kinds_are_reported_not_silently_skipped():
    sign = dict(id="X06", name="부호", kind="sign", severity="경고", description="d", concepts=["ifrs-full:Assets"])
    rep = run(catalog(X01, sign), factset(fact("Assets", 1 * M), fact("Liabilities", 1 * M), fact("Equity", 0)))
    assert "X06" in rep.skipped_rules and rep.summary() == {"X01": {"일치": 1}}


# ===== 2-4: 죽은 검사 막기 =====
import pytest
from pydantic import ValidationError

from app.engine.sensitivity import check_liveness


def test_self_comparison_is_rejected_at_load():
    """합계와 같은 숫자를 구성요소로 쓰는 식은 항상 맞으므로 로딩 때 거절."""
    bad = dict(id="X09", name="자기비교", kind="equation", severity="오류", description="d",
               equations=[{"total": "ifrs-full:ProfitLoss", "parts": ["ifrs-full:ProfitLoss"]}])
    with pytest.raises(ValidationError, match="자기 자신"):
        Rule.model_validate(bad)
    # 같은 계정이라도 조건(자본변동표 열)이 다르면 다른 숫자 → 허용
    ok = dict(bad, equations=[{"total": {"concept": "ifrs-full:ProfitLoss",
                                         "dims": {EQUITY_AXIS: "ifrs-full:RetainedEarningsMember"}},
                               "parts": ["ifrs-full:ProfitLoss"]}])
    Rule.model_validate(ok)


def test_liveness_all_evidence_matters():
    fs = factset(fact("Assets", 300 * M), fact("Liabilities", 100 * M), fact("Equity", 200 * M))
    c = catalog(X01)
    s = check_liveness(c, fs, run(c, fs))
    assert (s.results_checked, s.perturbations, s.caught) == (1, 3, 3) and s.all_live


def test_liveness_flags_fragile_check():
    """같은 숫자가 중복 태깅돼 있으면, 하나만 바뀌어도 '불일치'가 아니라 '판단 불가'로 빠진다 → 약한 검사로 표시."""
    dup = Fact(concept="ifrs-full:Equity", scope="연결", period=inst(E25), unit="KRW", decimals="-6",
               value=str(200 * M), context_id="Equity-dup")
    fs = factset(fact("Assets", 300 * M), fact("Liabilities", 100 * M), fact("Equity", 200 * M), dup)
    c = catalog(X01)
    s = check_liveness(c, fs, run(c, fs))
    assert not s.all_live and any("Equity" in d and "판단 불가" in d for d in s.dead)
