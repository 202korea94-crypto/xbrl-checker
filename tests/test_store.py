"""결과 저장 테스트 — 서버를 다시 켜도(일꾼 줄이 새로 생겨도) 끝난 결과를 찾을 수 있는가."""

import time

from fastapi.testclient import TestClient

from app.api.jobs import JobQueue
from app.api.main import app, get_jobs, get_store, stored_from
from app.api.store import ReportStore, StoredReport
from app.service.pipeline import Pipeline, PipelineError
from tests.test_checks import M, X01, catalog
from tests.test_pipeline import dirs, make_filing  # noqa: F401  (dirs 는 pytest fixture)


def wait(jobs):
    for _ in range(200):
        if all(j.status in ("완료", "실패") for j in jobs.jobs.values()):
            return
        time.sleep(0.02)


def test_id_must_be_plain_job_id(tmp_path):
    store = ReportStore(tmp_path)
    assert store.get("../../.env") is None and store.get("ABC") is None      # 경로 장난·모양이 다른 id 는 아예 안 읽음


def test_results_survive_restart_and_can_be_listed(dirs, tmp_path):
    raw, facts = dirs
    make_filing(raw, facts, 2025, 300 * M, 100 * M, 150 * M)
    store = ReportStore(tmp_path / "reports")

    def no_dart(q, y):
        raise PipelineError("공시 없음")

    pipeline = Pipeline(catalog(X01), fetcher=no_dart, raw_dir=raw, facts_dir=facts)
    jobs = JobQueue(pipeline, on_done=lambda j: store.save(stored_from(j)))
    ok, _ = jobs.submit("999999", 2025, with_prior=False)
    bad, _ = jobs.submit("888888", 2025)
    jobs.start(), wait(jobs)

    restarted = JobQueue(pipeline)                          # 서버 재시작 = 메모리의 작업 목록이 빈 새 줄
    app.dependency_overrides[get_jobs] = lambda: restarted
    app.dependency_overrides[get_store] = lambda: store
    try:
        client = TestClient(app)
        body = client.get(f"/jobs/{ok.job_id}").json()
        assert body["status"] == "완료" and body["result"]["findings"][0]["rule_id"] == "X01"
        assert client.get(f"/jobs/{bad.job_id}").json()["error"] == "공시 없음"     # 실패도 이유와 함께 남음
        rows = client.get("/reports", params={"corp": "테스트전자"}).json()
        assert [r["report_id"] for r in rows] == [ok.job_id] and rows[0]["by_severity"] == {"오류": 1}
        assert len(client.get("/reports", params={"year": 2025}).json()) == 2
        full = client.get(f"/reports/{ok.job_id}").json()
        assert full["result"]["filing"]["rcept_no"] == "R2025" and full["format_version"] == 1
        assert client.get("/reports/0123456789ab").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_worker_keeps_going_when_saving_fails(dirs):
    raw, facts = dirs
    make_filing(raw, facts, 2025, 300 * M, 100 * M, 200 * M)

    def broken_save(job):
        raise OSError("디스크 가득 참")

    jobs = JobQueue(Pipeline(catalog(X01), raw_dir=raw, facts_dir=facts), on_done=broken_save)
    a, _ = jobs.submit("999999", 2025, with_prior=False)
    b, _ = jobs.submit("테스트전자", 2025, with_prior=False)
    jobs.start(), wait(jobs)
    assert a.status == b.status == "완료" and any("저장 실패" in n for n in a.notes)


def test_stored_report_round_trip(tmp_path):
    r = StoredReport(report_id="0123456789ab", status="실패", corp="x", year=2025, with_prior=True,
                     created_at="2026-12-10T21:00:00", finished_at=None, error="공시 없음")
    store = ReportStore(tmp_path)
    store.save(r)
    assert store.get("0123456789ab") == r and not list(tmp_path.glob("*.tmp"))
