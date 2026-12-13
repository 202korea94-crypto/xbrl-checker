"""
app/api/main.py — FastAPI 앱 [⑤ 창구 층, 4-1]

실행 (PC):
  uvicorn app.api.main:app --reload
  → 브라우저에서 http://127.0.0.1:8000/docs  (주소마다 '실행해 보기' 버튼이 있는 설명서가 자동으로 생김)

지금 있는 창구
  GET  /health           서버가 살아 있나 + 어떤 엔진·규칙 버전인가 (4-1)
  GET  /rules            규칙 목록 (한 줄씩) (4-1)
  GET  /rules/{id}       규칙 하나의 전체 내용 (설명, 대상 계정 전부) (4-1)
  POST /validate         검사 요청 → 접수번호 (바로 돌려줌, 실제 일은 줄에서 하나씩) (4-2)
  GET  /jobs/{job_id}    상태와 결과 (4-2) — 서버를 다시 켠 뒤에도 끝난 작업은 저장 파일에서 찾아 줌 (4-3)
  GET  /reports          저장된 검사 결과 목록 (회사·연도로 거르기) (4-3)
  GET  /reports/{id}     저장된 검사 결과 하나 (4-3)
  GET  /reports/{id}/findings/{n}/tables   n번째 불일치의 근거 숫자를 원래 표 모양으로 (5-2)
  GET  /dart/annual-reports   최근 며칠 사이 새로 나온 사업보고서 목록 (n8n 감시용, 서버의 DART 키 사용) (6-1)
  GET  /reports/{id}/digest   메일에 붙일 요약 (제목·본문·화면 링크) (6-1)
  GET  /jobs/{id}?wait=초     끝날 때까지 기다렸다가 응답 (n8n 용) (6-1)

설계 메모
  - 규칙 목록은 서버가 켜질 때 한 번 읽는다(get_catalog 를 캐시). 매 요청마다 YAML·CSV 를 읽을 필요가 없다.
    단, catalog.yaml 을 고치면 서버를 다시 켜야 반영된다 (--reload 로 켜면 코드 변경 시 자동 재시작).
  - get_catalog 를 '의존성'으로 주입한다 → 테스트에서 가짜 규칙 목록으로 바꿔 끼울 수 있다.
  - 이 파일은 '받아서 넘기고 모양을 바꾸는' 일만 한다. 검사 판단은 전부 엔진(app/engine)에 있다.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, status

from app.api.jobs import Job, JobQueue
from app.api.schemas import (EvidenceOut, FilingOut, FindingOut, Health, JobAccepted, JobOut, RuleDetail, RuleList,
                             RuleSummary, TableOut, TableRowOut, ValidateRequest, ValidationResult)
from app.sources import fact_store
from app.sources.presentation import candidate_roles, common_role, table_for
from app.engine.results import CheckResult, Report
from app.api.store import ReportStore, ReportSummary, StoredReport
from app.service.pipeline import Pipeline, locate
from app.engine.checks import ENGINE_VERSION
from app.rules.loader import Catalog, load_catalog
from app.rules.schema import Rule

app = FastAPI(
    title="XBRL 태깅 품질 검증기",
    version=ENGINE_VERSION,
    description="DART 사업보고서 XBRL 의 태깅 오류(부호·단위·반올림 자리·합계·연속성 등)를 규칙으로 검사한다. "
                "모든 결과에는 근거 숫자와 원본 위치(context)가 붙는다.",
)


@lru_cache
def get_catalog() -> Catalog:
    return load_catalog()


CatalogDep = Annotated[Catalog, Depends(get_catalog)]


def _summary(rule: Rule) -> dict:
    return dict(id=rule.id, name=rule.name, kind=rule.kind, severity=rule.severity,
                needs_prior_filing=rule.kind == "continuity",
                equations=[str(eq) for eq in rule.equations], concepts_count=len(rule.concepts))


@app.get("/health", response_model=Health, summary="서버 상태와 버전")
def health(catalog: CatalogDep) -> Health:
    return Health(engine_version=ENGINE_VERSION, catalog_version=catalog.version, rules=len(catalog.rules))


@app.get("/rules", response_model=RuleList, summary="규칙 목록")
def list_rules(catalog: CatalogDep) -> RuleList:
    return RuleList(catalog_version=catalog.version, engine_version=ENGINE_VERSION,
                    rules=[RuleSummary(**_summary(r)) for r in catalog.rules])


@app.get("/rules/{rule_id}", response_model=RuleDetail, summary="규칙 하나의 전체 내용",
         responses={404: {"description": "없는 규칙 ID"}})
def get_rule(rule_id: str, catalog: CatalogDep) -> RuleDetail:
    rule = next((r for r in catalog.rules if r.id == rule_id.upper()), None)
    if rule is None:
        raise HTTPException(status_code=404, detail=f"규칙 '{rule_id}' 이 없습니다. 있는 규칙: "
                                                    f"{', '.join(r.id for r in catalog.rules)}")
    return RuleDetail(**_summary(rule), description=rule.description.strip(), concepts=rule.concepts)


# ---- 4-2: 검사 요청 ----
@lru_cache
def get_store() -> ReportStore:
    return ReportStore()


def restore_units(saved: StoredReport) -> StoredReport:
    """예전(6-3 이전) 결과에는 근거 숫자의 단위가 없다 → 그 공시의 숫자 파일에서 접수번호·계정·컨텍스트로 복원.
    파일이 없으면 '?'(단위 미확인) — 원화로 가정하지 않는다 (E15: LG전자 주식 수가 '-96,940원'으로 보였음)."""
    if saved.result is None:
        return saved
    items = saved.result.findings + saved.result.undetermined
    if all(e.unit for f in items for e in f.evidence):
        return saved
    cache: dict[str, dict[tuple[str, str], str] | None] = {}
    this = saved.result.filing.rcept_no
    for f in items:
        for e in f.evidence:
            if e.unit:
                continue
            rcept = e.rcept_no or this
            if rcept not in cache:
                found = locate(rcept)
                cache[rcept] = ({(x.concept, x.context_id): x.unit for x in fact_store.load(found[1]).factset.facts}
                                if found else None)
            units = cache[rcept]
            e.unit = (units or {}).get((e.concept, e.context_id), "?")
        if not f.unit and f.evidence:
            f.unit = f.evidence[0].unit
    return saved


def stored_from(job: Job) -> StoredReport:
    return StoredReport(report_id=job.job_id, status=job.status, corp=job.query, year=job.year,
                        with_prior=job.with_prior, created_at=job.created_at, finished_at=job.finished_at,
                        error=job.error, notes=job.notes, result=to_result(job.report) if job.report else None)


@lru_cache
def get_jobs() -> JobQueue:
    """서버에 일꾼 줄은 하나만. 처음 쓰일 때 만들고 일꾼을 켠다. 끝난 작업은 파일로 저장."""
    jobs = JobQueue(Pipeline(get_catalog()), on_done=lambda job: get_store().save(stored_from(job)))
    jobs.start()
    return jobs


JobsDep = Annotated[JobQueue, Depends(get_jobs)]
StoreDep = Annotated[ReportStore, Depends(get_store)]
SEVERITY_ORDER = {"오류": 0, "경고": 1, "참고": 2}


def _filing(f) -> FilingOut | None:
    return None if f is None else FilingOut(corp_code=f.corp_code, corp_name=f.corp_name,
                                            fiscal_year=f.fiscal_year, rcept_no=f.rcept_no)


def _finding(r: CheckResult) -> FindingOut:
    return FindingOut(rule_id=r.rule_id, rule_name=r.rule_name, severity=r.severity, status=r.status, scope=r.scope,
                      period_end=str(r.period_end), equation=r.equation, pattern=r.pattern,
                      difference=None if r.difference is None else str(r.difference), reason=r.reason,
                      unit=r.evidence[0].unit if r.evidence else "",
                      evidence=[EvidenceOut(role=e.role, concept=e.concept, label=e.label, value=str(e.value),
                                            period=e.period, context_id=e.context_id, rcept_no=e.rcept_no, unit=e.unit)
                                for e in r.evidence])


def to_result(report: Report) -> ValidationResult:
    """엔진 결과(Report) → 바깥과 약속한 모양. '일치' 수백 건은 개수만, 사람이 볼 것만 목록으로."""
    found = sorted(report.findings, key=lambda r: (SEVERITY_ORDER.get(r.severity, 9), r.rule_id, r.scope))
    undecided = [r for r in report.results if r.status == "판단 불가"]
    return ValidationResult(filing=_filing(report.filing), prior_filing=_filing(report.prior_filing),
                            catalog_version=report.catalog_version, engine_version=report.engine_version,
                            summary=report.summary(), skipped_rules=report.skipped_rules,
                            prior_status=report.prior_status,
                            findings=[_finding(r) for r in found], undetermined=[_finding(r) for r in undecided])


def _job_out(job: Job, jobs: JobQueue) -> JobOut:
    return JobOut(job_id=job.job_id, status=job.status, step=job.step, queued_position=jobs.position(job.job_id),
                  corp=job.query, year=job.year, created_at=job.created_at, finished_at=job.finished_at,
                  error=job.error, notes=job.notes, result=to_result(job.report) if job.report else None)


@app.post("/validate", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED,
          summary="검사 요청 (접수번호를 바로 돌려줌)")
def validate(req: ValidateRequest, jobs: JobsDep) -> JobAccepted:
    job, created = jobs.submit(req.corp.strip(), req.year, req.with_prior, req.refresh, req.rcept_no)
    return JobAccepted(job_id=job.job_id, status=job.status, queued_position=jobs.position(job.job_id),
                       duplicate=not created, check_url=f"/jobs/{job.job_id}")


@app.get("/jobs/{job_id}", response_model=JobOut, summary="검사 상태와 결과",
         responses={404: {"description": "없는 접수번호"}})
def get_job(job_id: str, jobs: JobsDep, store: StoreDep,
            wait: int = Query(0, ge=0, le=900, description="끝날 때까지 최대 몇 초 기다릴지 (0 = 바로 응답)")) -> JobOut:
    job = jobs.wait(job_id, wait) if wait else jobs.jobs.get(job_id)
    if job is not None:
        return _job_out(job, jobs)
    saved = store.get(job_id)                    # 서버를 다시 켰어도 끝난 작업은 파일에 있다
    if saved is None:
        raise HTTPException(status_code=404, detail=f"접수번호 '{job_id}' 가 없습니다")
    return JobOut(job_id=saved.report_id, status=saved.status, step="", queued_position=0, corp=saved.corp,
                  year=saved.year, created_at=saved.created_at, finished_at=saved.finished_at, error=saved.error,
                  notes=saved.notes, result=saved.result)


@app.get("/reports", response_model=list[ReportSummary], summary="저장된 검사 결과 목록 (최근 것부터)")
def list_reports(store: StoreDep, corp: str | None = Query(None, description="종목코드·고유번호·회사명"),
                 year: int | None = None, limit: int = Query(50, ge=1, le=500)) -> list[ReportSummary]:
    return store.list(corp=corp, year=year, limit=limit)


@app.get("/reports/{report_id}", response_model=StoredReport, summary="저장된 검사 결과 하나",
         responses={404: {"description": "없는 결과"}})
def get_report(report_id: str, store: StoreDep) -> StoredReport:
    saved = store.get(report_id)
    if saved is None:
        raise HTTPException(status_code=404, detail=f"결과 '{report_id}' 가 없습니다")
    return restore_units(saved)


@app.get("/reports/{report_id}/findings/{n}/tables", response_model=list[TableOut],
         summary="불일치 하나의 근거 숫자를 공시의 원래 표 모양으로 (앞뒤 행과 함께)",
         responses={404: {"description": "없는 결과·번호, 또는 원본 공시 파일이 이 PC 에 없음"}})
def finding_tables(report_id: str, n: int, store: StoreDep) -> list[TableOut]:
    saved = store.get(report_id)
    if saved is None or saved.result is None or not 0 <= n < len(saved.result.findings):
        raise HTTPException(status_code=404, detail="없는 결과 또는 번호")
    finding, this = saved.result.findings[n], saved.result.filing.rcept_no
    # 1) 근거마다 원본·숫자 파일을 찾고, 보여 줄 수 있는 표 후보를 모은다
    loaded = []
    for ev in finding.evidence[:6]:                            # 근거가 많아도 표는 몇 개면 충분
        rcept = ev.rcept_no or this
        found = locate(rcept)
        if found is None:
            continue
        zip_path, facts_path = found
        fs = fact_store.load(facts_path).factset
        loaded.append((ev, rcept, zip_path, fs, candidate_roles(zip_path, fs, ev.concept, ev.context_id)))
    # 2) 두 해 공시를 비교하는 결과면 두 공시 모두에 있는 '같은 표'를 고른다 (6-3)
    by_filing: dict[str, list[str]] = {}
    for _, rcept, _, _, cands in loaded:
        by_filing.setdefault(rcept, cands)
    shared = common_role(list(by_filing.values())) if len(by_filing) > 1 else None
    note = ""
    if len(by_filing) > 1 and shared is None:
        firsts = {r: (c[0] if c else "-") for r, c in by_filing.items()}
        note = ("두 공시에서 이 숫자가 같은 표에 함께 있지 않아 서로 다른 표를 보여 줍니다 ("
                + " / ".join(f"{'이번' if r == this else '전년도'} 공시 {code}" for r, code in firsts.items()) + ")")
    # 3) 표 그리기
    tables: dict[tuple[str, str], TableOut] = {}
    for ev, rcept, zip_path, fs, _ in loaded:
        t = table_for(zip_path, fs, ev.concept, ev.context_id, role_code=shared)
        if t is None:
            continue
        key = (rcept, t.role)
        if key in tables:                                      # 같은 표에 근거가 여럿이면 표시만 더함
            for row in tables[key].rows:
                row.flagged = row.flagged or (row.concept == ev.concept and not row.period_start)
            continue
        tables[key] = TableOut(rcept_no=rcept, which="이번 공시" if rcept == this else "전년도 공시", role=t.role,
                               title=t.title, trimmed=t.trimmed, unit=t.unit, note=note,
                               rows=[TableRowOut(**{k: v for k, v in vars(r).items()}) for r in t.rows])
    if not tables:
        raise HTTPException(status_code=404, detail="원본 공시 파일(data/raw)이나 숫자 파일(data/facts)이 이 PC 에 없습니다")
    return sorted(tables.values(), key=lambda t: t.which != "이번 공시")


# ---- 6-1: n8n 자동화 ----
import os  # noqa: E402
import re as _re  # noqa: E402
from datetime import date, timedelta  # noqa: E402

from app.api.schemas import Digest, NewFiling  # noqa: E402
from app.settings import get_settings  # noqa: E402
from app.sources.dart_client import DartClient, DartError  # noqa: E402

UI_URL = os.environ.get("XBRL_UI_URL", "http://localhost:8501")


@app.get("/dart/annual-reports", response_model=list[NewFiling], summary="최근 새로 나온 사업보고서 (n8n 감시용)",
         responses={503: {"description": "서버에 DART 인증키가 없음"}, 502: {"description": "DART 오류"}})
def new_annual_reports(store: StoreDep, jobs: JobsDep,
                       days: int = Query(3, ge=1, le=90, description="오늘 포함 며칠 전부터 (넉넉히 — 겹치는 건 unchecked 가 거름)"),
                       listed_only: bool = Query(True, description="상장사(종목코드 있음)만"),
                       unchecked: bool = Query(True, description="이미 검사를 끝냈거나 검사 중인 접수번호는 빼기")) -> list[NewFiling]:
    """DART 키는 이 서버의 .env 에만 있다 — n8n 에 키를 넣지 않아도 된다.
    '오늘 0시부터'만 보면 어제 오전 감시 이후 접수된 공시가 빠진다 → 며칠을 넉넉히 보고, 이미 검사한 접수번호를 서버가 뺀다 (6-1b).
    상태(무엇을 검사했나)는 서버의 결과 파일이 기억하므로 n8n 은 단순하게 둔다."""
    settings = get_settings()
    if not settings.has_dart_key():
        raise HTTPException(status_code=503, detail="서버에 DART 인증키가 없습니다 (.env 의 DART_API_KEY)")
    end = date.today()
    try:
        rows = DartClient(settings.dart_api_key).list_annual_reports_between(
            (end - timedelta(days=days - 1)).strftime("%Y%m%d"), end.strftime("%Y%m%d"))
    except DartError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None
    done = (store.checked_rcept_nos(with_prior=True)          # 감시는 전년도 비교까지 하는 검사를 요구
            | {j.rcept_no for j in jobs.jobs.values() if j.rcept_no and j.with_prior and j.status in ("대기", "진행")}
            if unchecked else set())
    out = []
    for d in rows:
        if d["rcept_no"] in done:
            continue
        m = _re.search(r"\((\d{4})\.12\)", d.get("report_nm", ""))
        if listed_only and not d.get("stock_code", "").strip():
            continue
        out.append(NewFiling(rcept_no=d["rcept_no"], rcept_dt=d.get("rcept_dt", ""), corp_code=d.get("corp_code", ""),
                             corp_name=d.get("corp_name", ""), stock_code=d.get("stock_code", "").strip(),
                             report_nm=d.get("report_nm", ""), fiscal_year=int(m.group(1)) if m else None,
                             corrected="정정" in d.get("report_nm", "")))
    return out


def make_digest(saved: StoredReport, ui_url: str = UI_URL) -> Digest:
    """메일 요약 — 화면과 같은 기준(꼭 확인 → 확인 권장 → 참고)으로 앞의 몇 건만, 나머지는 화면 링크로."""
    from ui.view import finding_rows, headline, todo, tone   # 화면과 같은 색·순서 기준을 그대로 쓴다
    link = f"{ui_url}/?report={saved.report_id}"
    if saved.result is None:
        subj = f"[XBRL 검사 실패] {saved.corp} {saved.year}"
        text = f"{subj}\n이유: {saved.error}\n"
        return Digest(report_id=saved.report_id, has_findings=False, subject=subj, text=text,
                      html=f"<p>{subj}</p><p>이유: {saved.error}</p>", ui_url=link)
    res = saved.result.model_dump(mode="json")
    f0 = res["filing"]
    rows = finding_rows(res["findings"])
    n = {"의심": 0, "경고": 0, "참고": 0}
    for r in rows:
        n[r["_tone"]] += 1
    subj = (f"[XBRL 검사] {f0['corp_name']} {f0['fiscal_year']} 사업보고서 — "
            + (f"꼭 확인 {n['의심']} · 확인 권장 {n['경고']} · 참고 {n['참고']}" if rows else "불일치 없음"))
    lines, items = [subj, f"접수번호 {f0['rcept_no']} · 규칙 {res['catalog_version']}", ""], []
    for r in rows[:8]:
        f = res["findings"][r["_i"]]
        lines += [f"- [{r['구분']}] {f['rule_id']} {f['scope']} {f['period_end']}: {headline(f)}", f"    확인할 것: {todo(f)}"]
        color = {"의심": "#fbe8ec", "경고": "#fdf1dc", "참고": "#eef2f5"}[tone(f)]
        items.append(f'<li style="background:{color};padding:6px;margin:4px 0;list-style:none">'
                     f'<b>{r["구분"]}</b> · {f["rule_id"]} · {f["scope"]} {f["period_end"]}<br>{headline(f)}'
                     f'<br><span style="color:#555">확인할 것: {todo(f)}</span></li>')
    if len(rows) > 8:
        lines.append(f"…외 {len(rows) - 8}건")
    lines += ["", f"자세히 보기: {link}"]
    html = (f"<p><b>{subj}</b><br>접수번호 {f0['rcept_no']} · 규칙 {res['catalog_version']}</p><ul style='padding:0'>"
            + "".join(items) + "</ul>" + (f"<p>…외 {len(rows) - 8}건</p>" if len(rows) > 8 else "")
            + f'<p><a href="{link}">결과 화면에서 자세히 보기</a></p>')
    return Digest(report_id=saved.report_id, has_findings=bool(rows), subject=subj, text="\n".join(lines),
                  html=html, ui_url=link)


@app.get("/reports/{report_id}/digest", response_model=Digest, summary="메일에 붙일 요약 (n8n 용)",
         responses={404: {"description": "없는 결과"}, 409: {"description": "검사가 아직 진행 중"}})
def report_digest(report_id: str, store: StoreDep, jobs: JobsDep) -> Digest:
    saved = store.get(report_id)
    job = jobs.jobs.get(report_id)
    if saved is None and job is not None and job.status in ("대기", "진행"):
        # 아직 끝나지 않음 — '없음(404)'이 아니라 '진행 중(409)'. n8n 은 이 공시를 건너뛰고, 다음 감시가 다시 잡는다 [E15]
        raise HTTPException(status_code=409, detail=f"검사가 아직 {job.status} 중입니다 (단계: {job.step or '-'})")
    if saved is None and job is not None and job.status in ("완료", "실패"):
        saved = stored_from(job)          # 끝난 직후 파일 저장 전의 아주 짧은 틈 — 메모리의 결과로 만든다
    if saved is None:
        raise HTTPException(status_code=404, detail=f"결과 '{report_id}' 가 없습니다")
    return make_digest(restore_units(saved))
