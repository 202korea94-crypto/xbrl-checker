"""엔진 테스트 — 작은 가짜 공시로: 맞는 건 일치, 틀린 건 불일치, 못 찾으면 판단 불가 (임의로 넘기지 않음)."""

from datetime import date

from app.engine.checks import run
from app.engine.sensitivity import check_liveness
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


def test_sign_rule():
    """X06: 음수가 될 수 없는 계정이 음수면 경고. 본문 숫자만, 연결·별도 모두."""
    sign = dict(id="X06", name="부호", kind="sign", severity="경고", description="d",
                concepts=["ifrs-full:Inventories"])
    rep = run(catalog(sign), factset(
        fact("Inventories", 52 * M), fact("Inventories", -3 * M, "별도"),
        fact("Inventories", -9 * M, dims=(("ifrs-full:ClassesOfInventoriesAxis", "x:Member"),))))   # 주석 세부 → 대상 아님
    got = sorted((r.scope, r.status) for r in rep.results)
    assert got == [("별도", "불일치"), ("연결", "일치")]
    bad = rep.findings[0]
    assert bad.severity == "경고" and "부호" in bad.reason


def test_sign_liveness_flips_value():
    """부호 검사의 민감도 검사는 값을 음수로 뒤집어 본다."""
    sign = dict(id="X06", name="부호", kind="sign", severity="경고", description="d",
                concepts=["ifrs-full:Inventories"])
    fs = factset(fact("Inventories", 0))                     # 0 도 정상 (음수가 아님)
    c = catalog(sign)
    s = check_liveness(c, fs, run(c, fs))
    assert (s.perturbations, s.caught) == (1, 1)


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


# ===== 2-5: X05 전기 숫자 연속성 (공시 2개) =====
X05 = dict(id="X05", name="연속성", kind="continuity", severity="경고", description="d",
           concepts=["ifrs-full:Assets", "ifrs-full:ProfitLoss"])
E23 = date(2023, 12, 31)


def filing(fy, *facts):
    return FactSet(filing=FilingRef(corp_code="1", corp_name="테스트", fiscal_year=fy, rcept_no=f"R{fy}", sha256="0" * 64),
                   facts=list(facts))


def test_continuity_compares_every_overlapping_period():
    cur = filing(2025,
                 fact("Assets", 300 * M), fact("Assets", 250 * M, period=inst(E24)), fact("Assets", 200 * M, period=inst(E23)),
                 fact("ProfitLoss", 40 * M, period=year(2025)), fact("ProfitLoss", 30 * M, period=year(2024)))
    old = filing(2024,
                 fact("Assets", 250 * M, period=inst(E24)), fact("Assets", 190 * M, period=inst(E23)),   # 2023년 말이 1,000만 원 다름
                 fact("ProfitLoss", 30 * M, period=year(2024)))
    rep = run(catalog(X05), cur, prior=old)
    got = sorted((r.equation.split(" ")[0], r.period_end, r.status) for r in rep.results)
    assert got == [("Assets", E23, "불일치"), ("Assets", E24, "일치"),          # 2025 숫자는 비교 대상 아님
                   ("ProfitLoss", E24, "일치")]
    bad = next(r for r in rep.results if r.status == "불일치")
    assert bad.difference == 10 * M and "재작성" in bad.reason
    assert {e.rcept_no for e in bad.evidence} == {"R2025", "R2024"}           # 어느 공시 숫자인지 기록
    assert rep.prior_filing.fiscal_year == 2024


def test_continuity_rounding_boundary():
    """백만 원 단위 숫자 2개의 차이 100만 원은 반올림으로 설명됨 (허용오차 50만+50만)."""
    cur = filing(2025, fact("Assets", 200 * M, period=inst(E23)))
    old = filing(2024, fact("Assets", 199 * M, period=inst(E23)))
    assert run(catalog(X05), cur, prior=old).results[0].status == "일치"


def test_continuity_without_prior_is_reported():
    rep = run(catalog(X05), filing(2025, fact("Assets", 1 * M)))
    assert "X05" in rep.skipped_rules and "2024" in rep.skipped_rules["X05"]


def test_wrong_prior_filing_is_refused():
    with pytest.raises(ValueError, match="전기 공시"):
        run(catalog(X05), filing(2025), prior=filing(2023))


def test_continuity_missing_period_in_prior():
    cur = filing(2025, fact("Assets", 200 * M, period=inst(E23)))
    rep = run(catalog(X05), cur, prior=filing(2024))
    assert rep.results[0].status == "판단 불가" and "숫자 없음" in rep.results[0].reason


def test_continuity_liveness_both_sides():
    cur = filing(2025, fact("Assets", 250 * M, period=inst(E24)))
    old = filing(2024, fact("Assets", 250 * M, period=inst(E24)))
    c = catalog(X05)
    s = check_liveness(c, cur, run(c, cur, prior=old), prior=old)
    assert (s.perturbations, s.caught) == (2, 2)                             # 이번 공시·전기 공시 양쪽 모두


# ---- 0.3.0: 사용자 검토에서 찾은 '조용한 통과' 두 가지 ----
X03_ATTR = dict(id="X03", name="귀속", kind="equation", severity="오류", description="d", equations=[{
    "scopes": ["연결"], "total": "ifrs-full:ProfitLoss",
    "parts": ["ifrs-full:ProfitLossAttributableToOwnersOfParent", "ifrs-full:ProfitLossAttributableToNoncontrollingInterests"]}])


def test_different_period_is_never_used_to_match():
    """연간 당기순이익 100 = 4분기(3개월) 지배 80 + 비지배 20 → 예전(0.2.x)엔 '일치'. 기간이 다르면 대사하지 않는다."""
    rep = run(catalog(X03_ATTR), factset(
        fact("ProfitLoss", 100 * M, period=year(2025)),
        fact("ProfitLossAttributableToOwnersOfParent", 80 * M, period=year(2025, start_month=10)),
        fact("ProfitLossAttributableToNoncontrollingInterests", 20 * M, period=year(2025, start_month=10))))
    (r,) = [r for r in rep.results if r.period_end == E25]
    assert r.status == "판단 불가" and "같은 기간" in r.reason and "2025-10-01" in r.reason


def test_prior_duration_term_needs_prior_year_start():
    """전기 항은 합계 기간을 1년 앞당긴 기간이어야 한다 (종료일만 맞는 다른 기간은 안 됨)."""
    rule = dict(id="X98", name="전기", kind="equation", severity="오류", description="d", equations=[{
        "scopes": ["연결"], "total": "ifrs-full:Revenue", "parts": [{"concept": "ifrs-full:CostOfSales", "period": "prior"}]}])
    rep = run(catalog(rule), factset(fact("Revenue", 5 * M, period=year(2025)),
                                     fact("CostOfSales", 5 * M, period=year(2024, start_month=7))))
    assert [r.status for r in rep.results if r.period_end == E25] == ["판단 불가"]
    rep = run(catalog(rule), factset(fact("Revenue", 5 * M, period=year(2025)), fact("CostOfSales", 5 * M, period=year(2024))))
    assert [r.status for r in rep.results if r.period_end == E25] == ["일치"]


def test_instant_total_takes_12_month_flow():
    """합계가 시점(기말현금)이면 그 기말로 끝나는 12개월 증감만 쓴다."""
    rule = dict(id="X04", name="현금", kind="equation", severity="오류", description="d", equations=[{
        "total": "ifrs-full:CashAndCashEquivalents", "parts": ["ifrs-full:IncreaseDecreaseInCashAndCashEquivalents"]}])
    rep = run(catalog(rule), factset(fact("CashAndCashEquivalents", 7 * M),
                                     fact("IncreaseDecreaseInCashAndCashEquivalents", 7 * M, period=year(2025, start_month=10))))
    assert [r.status for r in rep.results if r.scope == "연결"] == ["판단 불가"]


def test_missing_total_is_reported_not_silent():
    """부채·자본은 있는데 자산총계만 없으면 → 예전엔 결과 0건. 이제 '합계 누락'으로 남는다."""
    rep = run(catalog(X01), factset(fact("Liabilities", 1 * M), fact("Equity", 2 * M)))
    (r,) = rep.results
    assert r.status == "판단 불가" and r.reason.startswith("합계 누락") and "Assets" in r.reason
    assert {e.concept for e in r.evidence} == {"ifrs-full:Liabilities", "ifrs-full:Equity"}


def test_missing_total_only_for_report_columns_and_when_parts_exist():
    """3년치 재무상태표의 추가 열(전전기말)이나 식의 숫자가 하나도 없는 별도 재무제표는 누락으로 보지 않는다."""
    rep = run(catalog(X01), factset(
        fact("Assets", 3 * M), fact("Liabilities", 1 * M), fact("Equity", 2 * M),
        fact("Assets", 3 * M, period=inst(E24)), fact("Liabilities", 1 * M, period=inst(E24)), fact("Equity", 2 * M, period=inst(E24)),
        fact("Liabilities", 1 * M, period=inst(date(2023, 12, 31)))))
    assert sorted(r.status for r in rep.results) == ["일치", "일치"]


# ---- 0.3.1: E11 에서 본 잡음 세 가지 ----
CASH = dict(id="X04", name="현금", kind="equation", severity="오류", description="d", equations=[
    {"scopes": ["연결"], "total": "dart:CashAndCashEquivalentsAtEndOfPeriodCf",
     "parts": ["dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", "ifrs-full:IncreaseDecreaseInCashAndCashEquivalents"],
     "alt_parts": [["dart:CashAndCashEquivalentsAtBeginningOfPeriodCf",
                    "ifrs-full:IncreaseDecreaseInCashAndCashEquivalentsBeforeEffectOfExchangeRateChanges",
                    "ifrs-full:EffectOfExchangeRateChangesOnCashAndCashEquivalents"]]},
    {"scopes": ["연결"], "total": "dart:CashAndCashEquivalentsAtBeginningOfPeriodCf",
     "parts": [{"concept": "ifrs-full:CashAndCashEquivalents", "period": "prior"}]}])


def test_alternative_parts_when_company_splits_fx_effect():
    """DL이앤씨처럼 '환율효과 전 증감 + 환율효과'로 나눠 태깅하면 대체식으로 대사 (예전엔 '증감 숫자 없음')."""
    rep = run(catalog(CASH), factset(
        fact("Assets", 9 * M), fact("Assets", 9 * M, period=inst(E24)),
        fact("dart:CashAndCashEquivalentsAtEndOfPeriodCf", 100 * M),
        fact("dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", 80 * M),
        fact("IncreaseDecreaseInCashAndCashEquivalentsBeforeEffectOfExchangeRateChanges", 15 * M, period=year(2025)),
        fact("EffectOfExchangeRateChangesOnCashAndCashEquivalents", 5 * M, period=year(2025)),
        fact("CashAndCashEquivalents", 80 * M, period=inst(E24))))
    (r,) = [r for r in rep.results if r.equation.startswith("CashAndCashEquivalentsAtEndOfPeriodCf")]
    assert r.status == "일치" and "대체식" in r.note and "BeforeEffect" in r.equation


def test_prior_period_outside_the_report_is_not_applicable():
    """전전기 기초현금(공시에 없는 그 전 기말 현금이 필요) → 판단 불가가 아니라 해당 없음 (E11: 거의 모든 회사 2건씩)."""
    rep = run(catalog(CASH), factset(
        fact("Assets", 9 * M), fact("Assets", 9 * M, period=inst(E24)),
        fact("dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", 80 * M),
        fact("dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", 70 * M, period=inst(E24)),   # 전기 열의 기초 = 전전기말
        fact("CashAndCashEquivalents", 80 * M, period=inst(E24))))
    got = [(r.period_end, r.status) for r in rep.results if r.equation.startswith("CashAndCashEquivalentsAtBeginning")]
    assert got == [(E25, "일치")]


def test_six_month_fiscal_period_uses_previous_balance_sheet_date():
    """리츠처럼 6개월 결산이면 '전기'는 1년 전이 아니라 직전 기말(6월 말) (E11: 이리츠코크렙 X04 오탐)."""
    J24 = date(2024, 6, 30)
    half = Period(kind="duration", start=date(2024, 7, 1), end=E24)
    rep = run(catalog(CASH), factset(
        fact("Assets", 9 * M, period=inst(E24)), fact("Assets", 9 * M, period=inst(J24)),
        fact("dart:CashAndCashEquivalentsAtEndOfPeriodCf", 30 * M, period=inst(E24)),
        fact("dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", 20 * M, period=inst(E24)),
        fact("IncreaseDecreaseInCashAndCashEquivalents", 10 * M, period=half),
        fact("CashAndCashEquivalents", 20 * M, period=inst(J24)),
        fact("CashAndCashEquivalents", 99 * M, period=inst(date(2023, 12, 31)))))       # 1년 전 — 쓰면 안 됨
    assert {(r.equation.split(" ")[0], r.status) for r in rep.results if r.period_end == E24} == {
        ("CashAndCashEquivalentsAtEndOfPeriodCf", "일치"), ("CashAndCashEquivalentsAtBeginningOfPeriodCf", "일치")}


def test_liveness_works_for_alternative_formula():
    """대체식으로 일치한 결과도 민감도 검사가 돌아야 한다 (PC 실행에서 StopIteration 으로 멈춘 버그)."""
    fs = factset(
        fact("Assets", 9 * M), fact("Assets", 9 * M, period=inst(E24)),
        fact("dart:CashAndCashEquivalentsAtEndOfPeriodCf", 100 * M),
        fact("dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", 80 * M),
        fact("IncreaseDecreaseInCashAndCashEquivalentsBeforeEffectOfExchangeRateChanges", 15 * M, period=year(2025)),
        fact("EffectOfExchangeRateChangesOnCashAndCashEquivalents", 5 * M, period=year(2025)),
        fact("CashAndCashEquivalents", 80 * M, period=inst(E24)))
    cat = catalog(CASH)
    rep = run(cat, fs)
    live = check_liveness(cat, fs, rep)
    assert live.results_checked >= 1 and not live.dead


def test_earliest_column_of_six_month_filer_uses_six_month_flow():
    """리츠의 가장 이른 열(앞 기말이 공시에 없음)도 기말 간격(6개월)으로 기간을 정한다 (E12 이리츠코크렙 판단 불가 2건)."""
    J24, D23 = date(2024, 6, 30), date(2023, 12, 31)
    rep = run(catalog(CASH), factset(
        fact("Assets", 9 * M, period=inst(E24)), fact("Assets", 9 * M, period=inst(J24)), fact("Assets", 9 * M, period=inst(D23)),
        fact("dart:CashAndCashEquivalentsAtEndOfPeriodCf", 30 * M, period=inst(D23)),
        fact("dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", 20 * M, period=inst(D23)),
        fact("IncreaseDecreaseInCashAndCashEquivalents", 10 * M,
             period=Period(kind="duration", start=date(2023, 7, 1), end=D23))))
    got = [r.status for r in rep.results if r.period_end == D23 and r.equation.startswith("CashAndCashEquivalentsAtEnd")]
    assert got == ["일치"]
