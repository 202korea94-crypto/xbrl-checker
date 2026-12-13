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


# ---- E15: 사용자 적대적 검토 4차 (근거 화면·자동화) ----
import zipfile  # noqa: E402

from app.sources.presentation import candidate_roles, table_for  # noqa: E402

LNK = 'xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"'


def _zip(path, links):
    """links: [(role 코드, 부모, [(자식, preferredLabel)])] 로 표시 링크베이스만 있는 가짜 공시."""
    body = ""
    for code, parent, kids in links:
        role = f"http://dart.fss.or.kr/role/ifrs/dart_2024-06-30_role-{code}"
        body += (f'<link:presentationLink xlink:role="{role}">'
                 f'<link:loc xlink:label="p" xlink:href="x.xsd#ifrs-full_{parent}"/>')
        for i, (kid, pl) in enumerate(kids):
            body += (f'<link:loc xlink:label="k{i}" xlink:href="x.xsd#ifrs-full_{kid}"/>'
                     f'<link:presentationArc xlink:from="p" xlink:to="k{i}" order="{i}"'
                     + (f' preferredLabel="{pl}"' if pl else "") + "/>")
        body += "</link:presentationLink>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("e_pre.xml", f"<link:linkbase {LNK}>{body}</link:linkbase>")
        z.writestr("e_lab-ko.xml", f"<link:linkbase {LNK}/>"), z.writestr("e.xsd", f"<schema {LNK}/>")


START = "http://www.xbrl.org/2003/role/periodStartLabel"


def test_opening_balance_of_instant_item_is_prior_year_end_not_closing(tmp_path):
    """[E15-1] 금양 재무활동 부채: 기초 480,918 / 기말 580,789 인데 기초 자리에 기말이 그대로 보였음."""
    _zip(tmp_path / "a.zip", [("D822380", "LiabilitiesArisingFromFinancingActivitiesAbstract",
                               [("LiabilitiesArisingFromFinancingActivities", START),
                                ("LiabilitiesArisingFromFinancingActivities", "")])])
    L = "LiabilitiesArisingFromFinancingActivities"
    fs = factset(fact("Assets", 9 * M), fact("Assets", 9 * M, period=inst(E24)),
                 fact(L, 580_789 * M), fact(L, 480_918 * M, period=inst(E24)))
    t = table_for(tmp_path / "a.zip", fs, f"ifrs-full:{L}", fs.facts[2].context_id)
    assert [(r.period_start, r.value) for r in t.rows] == [(True, str(480_918 * M)), (False, str(580_789 * M))]
    # 전기말 금액이 공시에 없으면 기말을 빌려 오지 않고 비워 둠 (행은 남김 → 화면에 '확인 불가')
    fs2 = factset(fact("Assets", 9 * M), fact("Assets", 9 * M, period=inst(E24)), fact(L, 580_789 * M))
    t2 = table_for(tmp_path / "a.zip", fs2, f"ifrs-full:{L}", fs2.facts[2].context_id)
    assert [(r.period_start, r.value) for r in t2.rows] == [(True, None), (False, str(580_789 * M))]


def test_separate_alert_never_opens_consolidated_statement(tmp_path):
    """[E15-2] 금양 별도 이연법인세부채 경보에 연결 재무상태표가 열렸음 — 본문 표는 연결/별도가 반드시 맞아야."""
    _zip(tmp_path / "a.zip", [("D210000", "StatementOfFinancialPositionAbstract", [("DeferredTaxLiabilities", "")]),
                              ("D210005", "StatementOfFinancialPositionAbstract", [("DeferredTaxLiabilities", "")]),
                              ("D838000", "DeferredTaxAbstract", [("DeferredTaxLiabilities", "")])])
    sep = fact("DeferredTaxLiabilities", 5 * M, scope="별도")
    fs = factset(sep)
    assert "D210000" not in candidate_roles(tmp_path / "a.zip", fs, sep.concept, sep.context_id)
    assert table_for(tmp_path / "a.zip", fs, sep.concept, sep.context_id, role_code="D210000").role != "D210000"


def test_old_result_units_are_restored_or_marked_unknown(tmp_path, monkeypatch):
    """[E15-4] 단위가 없던 예전 결과를 불러오면 '-96,940원' — 숫자 파일에서 복원하고, 못 하면 '?'(미확인)."""
    import app.api.main as main
    from app.api.schemas import EvidenceOut, FilingOut, FindingOut, ValidationResult
    ev = lambda r: EvidenceOut(role="값", concept="ifrs-full:NumberOfShareOptionsExercisedInSharebasedPaymentArrangement",  # noqa: E731
                               label="", value="-96940", period="", context_id="C1", rcept_no=r)
    res = ValidationResult(filing=FilingOut(corp_code="1", corp_name="a", fiscal_year=2025, rcept_no="20260706000276",
                                            sha256="0" * 64), prior_filing=None, catalog_version="", engine_version="",
                           summary={}, skipped_rules={}, undetermined=[],
                           findings=[FindingOut(rule_id="X11", rule_name="", severity="경고", status="불일치", scope="연결",
                                                period_end="2024-12-31", equation="", note="", reason="",
                                                evidence=[ev("20260706000276")]),
                                     FindingOut(rule_id="X11", rule_name="", severity="경고", status="불일치", scope="연결",
                                                period_end="2024-12-31", equation="", note="", reason="",
                                                evidence=[ev("20990101000000")])])
    facts_file = tmp_path / "f.facts.json"
    fs = factset(fact("NumberOfShareOptionsExercisedInSharebasedPaymentArrangement", -96940, unit="PURE"))
    fs.facts[0] = fs.facts[0].model_copy(update={"context_id": "C1"})
    fact_store.save(fs, {}, facts_file, "test")
    monkeypatch.setattr(main, "locate", lambda r: (tmp_path / "x.zip", facts_file) if r == "20260706000276" else None)
    saved = main.restore_units(StoredReport(report_id="0123456789ab", status="완료", corp="066570", year=2025,
                                            with_prior=True, created_at="", finished_at=None, result=res))
    assert [f.unit for f in saved.result.findings] == ["PURE", "?"]


def test_prior_year_download_failure_is_retried_but_true_absence_is_not(tmp_path):
    """[E15-5] 전년도 받기 실패로 X05·X09 를 건너뛴 검사가 '완료'로 감시에서 빠지면 탐지 누락 (삼성전자 X09 2건).
    DART 에 정말 없는 경우(신규 상장)만 완료로 센다."""
    raw, facts = tmp_path / "raw", tmp_path / "facts"
    _stored(raw, facts, SS, 2025, "20260310002820")

    def fails(q, y, rcept_no=None):
        raise PipelineError("통신 실패")

    def absent(q, y, rcept_no=None):
        raise PipelineError("[DART 013] 없음", absent=True)

    for fetcher, expected in ((fails, "받기·읽기 실패"), (absent, "DART 에 없음")):
        rep, _ = Pipeline(catalog(X01), fetcher=fetcher, builder=_never, raw_dir=raw, facts_dir=facts) \
            .validate("005930", 2025, with_prior=True)
        assert rep.prior_status == expected
        from app.api.main import to_result
        store = ReportStore(tmp_path / expected.replace(" ", ""))
        store.save(StoredReport(report_id="0123456789ab", status="완료", corp="005930", year=2025, with_prior=True,
                                created_at="", finished_at=None, result=to_result(rep)))
        assert (store.checked_rcept_nos(with_prior=True) == {"20260310002820"}) == (expected == "DART 에 없음")


def test_digest_of_running_job_says_in_progress_not_missing(tmp_path):
    """[E15-6] 대기 시간 초과 후 요약을 부르면 404 — '없음'이 아니라 '진행 중'(409)이어야 n8n 이 건너뛰고 다음에 다시 잡음."""
    from fastapi.testclient import TestClient
    from app.api.jobs import Job, JobQueue
    from app.api.main import app, get_jobs, get_store
    jobs = JobQueue(None)
    jobs.jobs["0123456789ab"] = Job(job_id="0123456789ab", query="005930", year=2025, with_prior=True, refresh=False,
                                    created_at="", status="진행", step="읽기")
    app.dependency_overrides[get_jobs] = lambda: jobs
    app.dependency_overrides[get_store] = lambda: ReportStore(tmp_path)
    try:
        r = TestClient(app).get("/reports/0123456789ab/digest")
        assert r.status_code == 409 and "진행" in r.json()["detail"]
    finally:
        app.dependency_overrides.clear()
