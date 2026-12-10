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
