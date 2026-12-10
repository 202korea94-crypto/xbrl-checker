"""받기 → 읽기 → 검사 흐름과 일꾼 줄 테스트 — DART·Arelle 대신 가짜 받기·읽기 함수를 끼운다."""

import hashlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.api.jobs import JobQueue
from app.api.main import app, get_jobs, get_store
from app.api.store import ReportStore
from app.models import FactSet, FilingRef
from app.service.pipeline import Pipeline, PipelineError
from app.sources import fact_store
from tests.test_checks import E24, M, X01, catalog, fact, inst
from tests.test_new_rules import X09

CORP = {"corp_code": "00000001", "corp_name": "테스트전자", "stock_code": "999999"}


def make_filing(raw, facts_dir, year, assets, liabilities, equity, with_facts=True):
    """가짜 공시: data/raw 에 zip + 기록(json), data/facts 에 숫자 파일 (with_facts=False 면 '아직 안 읽음')."""
    stem = f"{CORP['corp_code']}_{year}_R{year}"
    zip_path = raw / f"{stem}.zip"
    zip_path.write_bytes(f"zip-{year}".encode())
    (raw / f"{stem}.json").write_text(json.dumps({"corp": CORP, "fiscal_year": year, "zip_file": zip_path.name}),
                                      encoding="utf-8")
    end = E24.replace(year=year)
    fs = FactSet(filing=FilingRef(corp_code=CORP["corp_code"], corp_name=CORP["corp_name"], fiscal_year=year,
                                  rcept_no=f"R{year}", sha256=hashlib.sha256(zip_path.read_bytes()).hexdigest()),
                 facts=[fact("Assets", assets, period=inst(end)), fact("Liabilities", liabilities, period=inst(end)),
                        fact("Equity", equity, period=inst(end)),
                        fact("Assets", assets - 50 * M, period=inst(end.replace(year=year - 1)))])
    path = fact_store.facts_path(zip_path, facts_dir)
    if with_facts:
        fact_store.save(fs, {}, path, "test")
    return zip_path, fs


@pytest.fixture
def dirs(tmp_path):
    raw, facts = tmp_path / "raw", tmp_path / "facts"
    raw.mkdir(), facts.mkdir()
    return raw, facts


def test_reuses_downloaded_and_read_filings_without_dart_or_arelle(dirs):
    raw, facts = dirs
    make_filing(raw, facts, 2025, 300 * M, 100 * M, 200 * M)
    make_filing(raw, facts, 2024, 250 * M, 100 * M, 150 * M)
    boom = lambda *a: (_ for _ in ()).throw(AssertionError("부르면 안 됨"))
    steps = []
    report, notes = Pipeline(catalog(X01, X09), fetcher=boom, builder=boom, raw_dir=raw, facts_dir=facts) \
        .validate("999999", 2025, step=steps.append)
    assert report.filing.fiscal_year == 2025 and report.prior_filing.fiscal_year == 2024
    assert {r.rule_id for r in report.results} == {"X01", "X09"}
    assert steps == ["받기", "읽기", "받기", "읽기", "검사"] and any("Arelle 생략" in n for n in notes)


def test_reads_with_builder_when_numbers_not_saved_yet(dirs):
    raw, facts = dirs
    zip_path, fs = make_filing(raw, facts, 2025, 300 * M, 100 * M, 200 * M, with_facts=False)
    built = []

    def builder(z):                       # 진짜는 Arelle 을 별도 프로세스로 돌려 숫자 파일을 만든다
        built.append(z.name)
        fact_store.save(fs, {}, fact_store.facts_path(z, facts), "test")

    report, notes = Pipeline(catalog(X01), builder=builder, raw_dir=raw, facts_dir=facts) \
        .validate("테스트전자", 2025, with_prior=False)
    assert built == [zip_path.name] and report.summary()["X01"]["일치"] == 1


def test_missing_prior_year_is_a_note_not_a_failure(dirs):
    raw, facts = dirs
    make_filing(raw, facts, 2025, 300 * M, 100 * M, 200 * M)

    def no_dart(q, y):
        raise PipelineError("DART 인증키가 없어 새 공시를 받을 수 없습니다")

    report, notes = Pipeline(catalog(X01, X09), fetcher=no_dart, raw_dir=raw, facts_dir=facts).validate("999999", 2025)
    assert "X09" in report.skipped_rules and any("전년도(2024)" in n for n in notes)


def test_queue_dedupes_same_request_and_worker_survives_failures(dirs):
    raw, facts = dirs

    def no_dart(q, y):
        raise PipelineError("공시 없음")

    jobs = JobQueue(Pipeline(catalog(X01), fetcher=no_dart, raw_dir=raw, facts_dir=facts))
    a, new_a = jobs.submit("999999", 2025)
    b, new_b = jobs.submit("999999", 2025)
    assert a.job_id == b.job_id and new_a and not new_b                 # 같은 요청은 한 번만 줄에 섬
    c, _ = jobs.submit("888888", 2025)
    assert jobs.position(c.job_id) == 2
    jobs.start()
    for _ in range(100):
        if all(j.status in ("완료", "실패") for j in jobs.jobs.values()):
            break
        time.sleep(0.02)
    assert [j.status for j in jobs.jobs.values()] == ["실패", "실패"] and a.error == "공시 없음"


def test_validate_endpoint_end_to_end(dirs):
    raw, facts = dirs
    make_filing(raw, facts, 2025, 300 * M, 100 * M, 150 * M)            # 자산 ≠ 부채 + 자본 (5천만 원)
    make_filing(raw, facts, 2024, 250 * M, 100 * M, 150 * M)
    jobs = JobQueue(Pipeline(catalog(X01, X09), raw_dir=raw, facts_dir=facts))
    jobs.start()
    app.dependency_overrides[get_jobs] = lambda: jobs
    app.dependency_overrides[get_store] = lambda: ReportStore(raw / "reports")   # 진짜 output/ 에 안 쓰게
    try:
        client = TestClient(app)
        acc = client.post("/validate", json={"corp": "999999", "year": 2025})
        assert acc.status_code == 202 and acc.json()["check_url"].startswith("/jobs/")
        for _ in range(100):
            body = client.get(acc.json()["check_url"]).json()
            if body["status"] in ("완료", "실패"):
                break
            time.sleep(0.02)
        assert body["status"] == "완료", body
        res = body["result"]
        assert res["filing"]["corp_name"] == "테스트전자" and res["prior_filing"]["fiscal_year"] == 2024
        f = res["findings"][0]
        assert (f["rule_id"], f["severity"], f["difference"]) == ("X01", "오류", "50000000")
        assert f["evidence"][0]["context_id"]                          # 원본에서 다시 찾을 열쇠가 붙어 있음
        assert client.post("/validate", json={"corp": "", "year": 2025}).status_code == 422   # 빈 회사명 거절
        assert client.get("/jobs/없는번호").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_builder_child_process_writes_utf8(monkeypatch, tmp_path):
    """Windows: 출력을 파이프로 받으면 자식 파이썬이 cp949 로 쓰다 '—' 에서 멈춤 → UTF-8 을 강제하는지."""
    import subprocess

    from app.service import pipeline

    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 1, "", "실패")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    with pytest.raises(PipelineError):
        pipeline.default_builder(tmp_path / "x.zip")
    assert seen["env"]["PYTHONIOENCODING"] == "utf-8" and seen["encoding"] == "utf-8"
