"""일부러 틀린 입력으로 엔진을 속여 보는 테스트 — 사용자 검토(E11·E13)에서 재현한 '거짓 안심' 사례를 그대로 막는다.
각 테스트는 '결과 화면만 봐서는 틀린 걸 알 수 없는' 실패 하나를 다룬다: 틀린 일치, 사라진 검사, 과장된 경보, 멈춤."""

from datetime import date

from app.engine.checks import run
from app.rules.loader import Catalog, load_catalog
from tests.test_checks import E24, E25, X01, X03_ATTR, M, catalog, fact, factset, filing, inst, year
from tests.test_new_rules import X07, X09


# ---- 틀린 일치 ----
def test_quarter_parts_do_not_match_annual_total():
    """[E11-1] 연간 순이익 100 = 4분기 지배 80 + 비지배 20 → 일치가 아니라 판단 불가."""
    rep = run(catalog(X03_ATTR), factset(
        fact("ProfitLoss", 100 * M, period=year(2025)),
        fact("ProfitLossAttributableToOwnersOfParent", 80 * M, period=year(2025, start_month=10)),
        fact("ProfitLossAttributableToNoncontrollingInterests", 20 * M, period=year(2025, start_month=10))))
    assert [r.status for r in rep.results if r.period_end == E25] == ["판단 불가"]


def real_x04() -> Catalog:
    """실제 규칙 목록(catalog.yaml)의 X04 — 규칙 파일을 고쳐도 이 공격들이 계속 막히는지 본다."""
    return Catalog(version="real", rules=[load_catalog().get("X04")])


def _cash(*fx):
    return factset(fact("Assets", 9 * M), fact("Assets", 9 * M, period=inst(E24)),
                   fact("dart:CashAndCashEquivalentsAtEndOfPeriodCf", 100 * M),
                   fact("dart:CashAndCashEquivalentsAtBeginningOfPeriodCf", 80 * M),
                   fact("IncreaseDecreaseInCashAndCashEquivalentsBeforeEffectOfExchangeRateChanges", 20 * M, period=year(2025)),
                   *[fact("EffectOfExchangeRateChangesOnCashAndCashEquivalents", v * M, period=year(2025))
                     for v in fx])


def _flow(rep):
    return [(r.status, r.equation) for r in rep.results
            if r.equation.startswith("CashAndCashEquivalentsAtEnd") and "AtBeginningOfPeriodCf" in r.equation
            and r.period_end == E25]


def test_conflicting_fx_effect_is_not_skipped_by_alternative():
    """[E13-2] 기초 80 + 환율효과 전 20 = 기말 100. 환율효과 5 와 6 이 함께 있으면 → 환율효과를 뺀 대체식으로 '일치'가
    나오면 안 되고 판단 불가 (숫자가 '없을' 때만 대체식)."""
    (status, _), = _flow(run(real_x04(), _cash(5, 6)))
    assert status == "판단 불가"


def test_fx_effect_present_alone_is_checked_and_absent_row_uses_short_formula():
    (status, eq), = _flow(run(real_x04(), _cash(5)))
    assert status == "불일치" and "EffectOfExchangeRateChangesOnCash" in eq          # 80 + 20 + 5 ≠ 100
    (status, eq), = _flow(run(real_x04(), _cash()))
    assert status == "일치" and "EffectOfExchangeRateChangesOnCash" not in eq      # 환율효과 행 자체가 없는 회사


# ---- 사라진 검사 ----
def test_missing_current_total_assets_still_reported_for_current_year():
    """[E13-1] 당기 자산총계 칸만 지움(부채·자본은 남음) → 2025년 '합계 누락'이 나와야 함.
    (0.3.1~0.3.2 는 기말을 자산총계 날짜로만 골라 2025 검사가 통째로 사라짐)"""
    fs = factset(fact("Liabilities", 1 * M), fact("Equity", 2 * M),
                 fact("Assets", 3 * M, period=inst(E24)), fact("Liabilities", 1 * M, period=inst(E24)),
                 fact("Equity", 2 * M, period=inst(E24)))
    got = {(r.period_end, r.status) for r in run(catalog(X01), fs).results}
    assert got == {(E25, "판단 불가"), (E24, "일치")}
    (r,) = [r for r in run(catalog(X01), fs).results if r.period_end == E25]
    assert r.reason.startswith("합계 누락")


# ---- 과장된 경보 ----
def test_row_swap_requires_the_same_counterpart_both_ways():
    """[E13-3] A 의 값은 전년에 B 에, 전년 A 의 값은 지금 C 에 있음 → '서로 바뀜'이 아니라 '같은 금액 다른 계정'.
    A·B 가 서로 주고받은 경우만 '행 뒤바뀜'."""
    cur = filing(2025, fact("ProvA", 222 * M, period=inst(E24)), fact("ProvC", 27 * M, period=inst(E24)))
    old = filing(2024, fact("ProvA", 27 * M, period=inst(E24)), fact("ProvB", 222 * M, period=inst(E24)))
    got = {r.equation.split(" ")[0]: r.pattern for r in run(catalog(X09), cur, prior=old).findings}
    assert got["ProvA"] == "같은 금액 다른 계정"


# ---- 멈춤 ----
def test_zero_total_assets_does_not_crash_magnitude_rule():
    """[E13] 자산총계 0 + 다른 원화 금액 → 0으로 나누기로 검사 전체가 멈추면 안 됨. X07 은 이유와 함께 '실행 안 함'."""
    rep = run(catalog(X07, X01), factset(fact("Assets", 0), fact("Liabilities", 0), fact("Equity", 0),
                                         fact("Revenue", 5 * M, period=year(2025))))
    assert "X07" in rep.skipped_rules and "0 이하" in rep.skipped_rules["X07"]
    assert any(r.rule_id == "X01" for r in rep.results)


# ---- E14: 사용자 적대적 검토 3차 ----
import hashlib  # noqa: E402
import json  # noqa: E402

import pytest  # noqa: E402

from app.api.store import ReportStore, StoredReport  # noqa: E402
from app.models import FactSet, FilingRef  # noqa: E402
from app.service.pipeline import Pipeline, PipelineError  # noqa: E402
from app.sources import fact_store  # noqa: E402

GS = {"corp_code": "00120030", "corp_name": "GS건설", "stock_code": "006360"}
SS = {"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930"}


def _stored(raw, facts, corp, year, rcept, sub=""):
    """data/raw[/sub]/ 에 원본·기록, data/facts[/sub]/ 에 숫자 — build_facts 가 만드는 그대로의 위치."""
    (raw / sub).mkdir(parents=True, exist_ok=True)
    zip_path = raw / sub / f"{corp['corp_code']}_{year}_{rcept}.zip"
    zip_path.write_bytes(rcept.encode())
    zip_path.with_suffix(".json").write_text(json.dumps({"corp": corp, "fiscal_year": year, "zip_file": zip_path.name}),
                                             encoding="utf-8")
    fs = FactSet(filing=FilingRef(corp_code=corp["corp_code"], corp_name=corp["corp_name"], fiscal_year=year,
                                  rcept_no=rcept, sha256=hashlib.sha256(zip_path.read_bytes()).hexdigest()),
                 facts=[fact("Assets", 3 * M, period=inst(date(year, 12, 31))),
                        fact("Liabilities", 1 * M, period=inst(date(year, 12, 31))),
                        fact("Equity", 2 * M, period=inst(date(year, 12, 31)))])
    fact_store.save(fs, {}, fact_store.mirrored_facts_path(zip_path, raw, facts), "test")


def _never(*a):
    raise AssertionError("이미 있는 공시인데 받기·읽기를 다시 부름")


def test_stored_correction_in_versions_folder_is_found(tmp_path):
    """[E14-1] 정정본이 data/raw/versions/ 에 있고 숫자도 data/facts/versions/ 에 있음 → 다시 읽지 않고 그대로 검사.
    (예전엔 검사 쪽이 data/facts/ 바로 아래만 찾아 'XBRL 읽기 실패: [이미 있음]' 으로 실패)"""
    raw, facts = tmp_path / "raw", tmp_path / "facts"
    _stored(raw, facts, GS, 2025, "20260701000624", sub="versions")
    rep, _ = Pipeline(catalog(X01), fetcher=_never, builder=_never, raw_dir=raw, facts_dir=facts) \
        .validate("006360", 2025, with_prior=False, rcept_no="20260701000624")
    assert rep.filing.rcept_no == "20260701000624"


def test_receipt_number_of_another_company_or_year_is_refused(tmp_path):
    """[E14-2] GS건설 2024 를 요청하면서 삼성전자 2025 접수번호를 넣음 → 삼성전자 결과로 '완료'가 아니라 실패."""
    raw, facts = tmp_path / "raw", tmp_path / "facts"
    _stored(raw, facts, SS, 2025, "20260310002820")
    pipe = Pipeline(catalog(X01), fetcher=_never, builder=_never, raw_dir=raw, facts_dir=facts)
    with pytest.raises(PipelineError, match="회사"):
        pipe.validate("006360", 2024, with_prior=False, rcept_no="20260310002820")
    with pytest.raises(PipelineError, match="사업연도"):
        pipe.validate("005930", 2024, with_prior=False, rcept_no="20260310002820")
    rep, _ = pipe.validate("005930", 2025, with_prior=False, rcept_no="20260310002820")   # 맞으면 정상
    assert rep.filing.corp_name == "삼성전자"


def test_check_without_prior_year_does_not_count_for_the_watch(tmp_path):
    """[E14-3] 전년도 비교 없이 한 번 검사한 공시를 감시가 '검사 완료'로 빼면 X05·X09 경보를 놓친다."""
    from app.api.main import to_result
    store = ReportStore(tmp_path)
    rep = run(catalog(X01), FactSet(filing=FilingRef(corp_code="1", corp_name="a", fiscal_year=2025,
                                                      rcept_no="20260310002820", sha256="0" * 64), facts=[]))
    store.save(StoredReport(report_id="0123456789ab", status="완료", corp="005930", year=2025, with_prior=False,
                            created_at="", finished_at=None, result=to_result(rep)))
    assert store.checked_rcept_nos(with_prior=True) == set()
    assert store.checked_rcept_nos(with_prior=False) == {"20260310002820"}


def test_fx_effect_in_another_currency_is_not_treated_as_missing():
    """[E14-4] 환율효과 5 의 단위만 USD 로 바꾸면 '행 없음'으로 보고 80 + 20 = 100 대체식으로 '일치' → 판단 불가여야."""
    fs = _cash()
    fs.facts.append(fact("EffectOfExchangeRateChangesOnCashAndCashEquivalents", 5 * M, period=year(2025), unit="USD"))
    (status, _), = _flow(run(real_x04(), fs))
    assert status == "판단 불가"


def test_swap_needs_same_unit():
    """[E14-5] 현금 3,000원→9,000원, 주식 수 9,000주→3,000주 — 원화와 주식 수는 서로 뒤바뀔 수 없다."""
    cur = filing(2025, fact("Cash", 9000, period=inst(E24)), fact("Shares", 3000, period=inst(E24), unit="shares"))
    old = filing(2024, fact("Cash", 3000, period=inst(E24)), fact("Shares", 9000, period=inst(E24), unit="shares"))
    pats = {r.equation.split(" ")[0]: r.pattern for r in run(catalog(X09), cur, prior=old).findings}
    assert "행 뒤바뀜" not in pats.values()
