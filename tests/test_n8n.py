"""6-1 n8n 연동 테스트 — 새 사업보고서 목록, 회사코드(8자리)로 찾기, 기다렸다 응답(wait), 메일 요약(digest)."""

import time

import httpx
from fastapi.testclient import TestClient

from app.api.jobs import JobQueue
from app.api.main import app, get_jobs, get_store, make_digest, stored_from
from app.api.store import ReportStore, StoredReport
from app.service.pipeline import Pipeline
from app.sources.dart_client import DartClient
from tests.test_checks import M, X01, catalog
from tests.test_dart_client import KEY, fake_dart
from tests.test_pipeline import dirs, make_filing  # noqa: F401  (dirs 는 pytest fixture)


def test_find_corp_accepts_8_digit_corp_code():
    # 전년도 받기는 회사코드(8자리)로 찾는다 — 예전엔 종목코드(6자리)만 받아서 처음 보는 회사의 전년도가 실패했다
    dart = fake_dart()
    assert dart.find_corp("00164779").corp_name == "에스케이하이닉스"
    assert dart.find_corp("000660").corp_code == "00164779"


def _list_client(pages):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pages[int(request.url.params["page_no"]) - 1])
    return DartClient(KEY, http=httpx.Client(transport=httpx.MockTransport(handler)))


def test_list_between_pages_and_filters():
    row = lambda no, nm: {"rcept_no": no, "report_nm": nm, "corp_name": "a", "stock_code": "000001"}  # noqa: E731
    pages = [{"status": "000", "total_page": 2, "list": [row("1", "사업보고서 (2025.12)"), row("2", "반기보고서 (2025.06)")]},
             {"status": "000", "total_page": 2, "list": [row("3", "[첨부정정]사업보고서 (2025.12)"),
                                                          row("4", "[기재정정]사업보고서 (2025.12)")]}]
    got = _list_client(pages).list_annual_reports_between("20260301", "20260331")
    assert [d["rcept_no"] for d in got] == ["1", "4"]                  # 반기·첨부정정은 빠짐, 2쪽까지 읽음
    assert _list_client([{"status": "013", "message": "없음"}]).list_annual_reports_between("1", "2") == []


def _wait(jobs):
    for _ in range(200):
        if all(j.status in ("완료", "실패") for j in jobs.jobs.values()):
            return
        time.sleep(0.02)


def test_wait_then_digest(dirs, tmp_path):
    raw, facts = dirs
    make_filing(raw, facts, 2025, 300 * M, 100 * M, 150 * M)          # 자산 ≠ 부채+자본 → X01 불일치
    store = ReportStore(tmp_path / "reports")
    jobs = JobQueue(Pipeline(catalog(X01), raw_dir=raw, facts_dir=facts),
                    on_done=lambda j: store.save(stored_from(j)))
    jobs.start()
    app.dependency_overrides[get_jobs] = lambda: jobs
    app.dependency_overrides[get_store] = lambda: store
    try:
        client = TestClient(app)
        job_id = client.post("/validate", json={"corp": "999999", "year": 2025, "with_prior": False}).json()["job_id"]
        body = client.get(f"/jobs/{job_id}", params={"wait": 30}).json()     # 한 번 부르면 끝날 때까지 기다려 줌
        assert body["status"] == "완료"
        _wait(jobs)
        d = client.get(f"/reports/{job_id}/digest").json()
        assert d["has_findings"] and "꼭 확인 1" in d["subject"] and "X01" in d["text"]
        assert d["ui_url"].endswith(f"?report={job_id}") and d["ui_url"] in d["html"]
        assert client.get("/reports/0123456789ab/digest").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_digest_for_failed_report():
    r = StoredReport(report_id="0123456789ab", status="실패", corp="x", year=2025, with_prior=True,
                     created_at="", finished_at=None, error="공시 없음")
    d = make_digest(r, ui_url="http://ui")
    assert not d.has_findings and "실패" in d.subject and "공시 없음" in d.text


# ---- 6-1b: 감시 보완 (사용자 검토 E13) ----
import hashlib as _hashlib  # noqa: E402
import json as _json  # noqa: E402

from app.models import FactSet, FilingRef  # noqa: E402
from app.sources import fact_store  # noqa: E402
from tests.test_checks import E24, fact, inst  # noqa: E402
from tests.test_pipeline import CORP  # noqa: E402

ORIGINAL, CORRECTED = "20260316001192", "20260701000624"     # GS건설형: 3월 원본, 7월 정정본


def _filing(raw, facts_dir, rcept_no, equity):
    stem = f"{CORP['corp_code']}_2025_{rcept_no}"
    zip_path = raw / f"{stem}.zip"
    zip_path.write_bytes(f"zip-{rcept_no}".encode())
    (raw / f"{stem}.json").write_text(_json.dumps({"corp": CORP, "fiscal_year": 2025, "zip_file": zip_path.name}),
                                      encoding="utf-8")
    end = E24.replace(year=2025)
    fs = FactSet(filing=FilingRef(corp_code=CORP["corp_code"], corp_name=CORP["corp_name"], fiscal_year=2025,
                                  rcept_no=rcept_no, sha256=_hashlib.sha256(zip_path.read_bytes()).hexdigest()),
                 facts=[fact("Assets", 300 * M, period=inst(end)), fact("Liabilities", 100 * M, period=inst(end)),
                        fact("Equity", equity, period=inst(end))])
    fact_store.save(fs, {}, fact_store.facts_path(zip_path, facts_dir), "test")
    return zip_path


def test_requested_correction_is_checked_not_the_stored_original(dirs):
    """[E13] 원본이 이미 저장돼 있어도, 감시가 찾은 정정본 접수번호를 주면 그 정정본을 받아 검사한다."""
    raw, facts = dirs
    _filing(raw, facts, ORIGINAL, 150 * M)                           # 원본: 300 ≠ 100 + 150 (틀림)
    calls = []

    def fetcher(q, y, rcept_no=None):
        calls.append(rcept_no)
        return _filing(raw, facts, rcept_no, 200 * M)               # 정정본: 300 = 100 + 200

    pipe = Pipeline(catalog(X01), fetcher=fetcher, raw_dir=raw, facts_dir=facts)
    report, _ = pipe.validate("999999", 2025, with_prior=False, rcept_no=CORRECTED)
    assert calls == [CORRECTED] and report.filing.rcept_no == CORRECTED
    assert [r.status for r in report.results] == ["일치"]
    report, _ = pipe.validate("999999", 2025, with_prior=False)       # 접수번호 없이 부르면 예전처럼 저장된 것 중 최신
    assert report.filing.rcept_no in (ORIGINAL, CORRECTED)


def test_watch_list_skips_already_checked_filings(tmp_path, monkeypatch):
    """[E13] 감시는 며칠을 넉넉히 보고, 이미 검사한 접수번호는 서버가 뺀다 → 9시 이후 공시 누락·중복 검사 둘 다 없음."""
    import app.api.main as main

    class FakeSettings:
        dart_api_key = "x"

        def has_dart_key(self):
            return True

    rows = [{"rcept_no": r, "rcept_dt": "20260320", "corp_code": "1", "corp_name": "a", "stock_code": "000001",
             "report_nm": "사업보고서 (2025.12)"} for r in (ORIGINAL, CORRECTED)]
    seen = {}

    class FakeDart:
        def __init__(self, key):
            pass

        def list_annual_reports_between(self, bgn, end):
            seen["range"] = (bgn, end)
            return rows

    monkeypatch.setattr(main, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(main, "DartClient", FakeDart)
    store = ReportStore(tmp_path / "reports")
    from app.engine.checks import run
    from app.models import FactSet as _FS, FilingRef as _FR
    rep = run(catalog(X01), _FS(filing=_FR(corp_code="1", corp_name="a", fiscal_year=2025, rcept_no=ORIGINAL,
                                          sha256="0" * 64), facts=[]))
    rep.prior_status = "사용"
    store.save(StoredReport(report_id="0123456789ab", status="완료", corp="x", year=2025, with_prior=True,
                            created_at="", finished_at=None, result=main.to_result(rep)))
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_jobs] = lambda: JobQueue(None)
    try:
        client = TestClient(app)
        got = [r["rcept_no"] for r in client.get("/dart/annual-reports").json()]
        assert got == [CORRECTED]                                    # 원본은 이미 검사 → 빠짐
        b, e = seen["range"]
        assert int(e) - int(b) >= 2                                  # 기본 3일치를 본다
        assert len(client.get("/dart/annual-reports", params={"unchecked": False}).json()) == 2
    finally:
        app.dependency_overrides.clear()
