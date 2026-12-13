"""
app/api/store.py — 끝난 검사 결과를 파일로 남기고 다시 읽는다 [⑤ 창구 층, 4-3]

왜?
  - 4-2 까지 결과는 서버 메모리에만 있어서 서버를 끄면 사라졌다.
  - 감사 조서처럼 '언제, 어느 공시(접수번호)를, 어떤 규칙·엔진 버전으로 검사해 무엇이 나왔나'가 남아야
    나중에 다시 보고, 같은 공시를 다른 버전 규칙으로 돌린 결과와 비교할 수 있다.

저장 위치: output/reports/{report_id}.json   (output/ 은 .gitignore — 저장소에는 안 올라감)
  - report_id = 접수번호(job_id). 실패한 작업도 이유와 함께 남긴다 (왜 실패했는지도 기록).
  - 파일 이름으로 쓰는 id 는 정해진 모양(영문 소문자·숫자 12자)만 받는다 → '../../' 같은 경로 장난 차단.
"""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel

from app.api.schemas import ValidationResult
from app.settings import ROOT

REPORTS_DIR = ROOT / "output" / "reports"
ID_PATTERN = re.compile(r"^[0-9a-f]{12}$")
FORMAT_VERSION = 1


class StoredReport(BaseModel):
    format_version: int = FORMAT_VERSION
    report_id: str
    status: str                      # 완료 / 실패
    corp: str
    year: int
    with_prior: bool
    created_at: str
    finished_at: str | None
    error: str | None = None
    notes: list[str] = []
    result: ValidationResult | None = None


class ReportSummary(BaseModel):
    """목록용 한 줄 — 결과 본문 없이."""
    report_id: str
    status: str
    corp: str
    corp_name: str | None
    year: int
    rcept_no: str | None
    finished_at: str | None
    catalog_version: str | None
    findings: int
    by_severity: dict[str, int]


class ReportStore:
    def __init__(self, directory: Path = REPORTS_DIR):
        self.dir = directory

    def _path(self, report_id: str) -> Path | None:
        return self.dir / f"{report_id}.json" if ID_PATTERN.match(report_id) else None

    def save(self, report: StoredReport) -> Path:
        path = self._path(report.report_id)
        if path is None:
            raise ValueError(f"저장할 수 없는 id: {report.report_id}")
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")                       # 다 쓴 뒤 이름을 바꿔, 반쯤 쓴 파일이 남지 않게
        tmp.write_text(report.model_dump_json(indent=1), encoding="utf-8")
        tmp.replace(path)
        return path

    def get(self, report_id: str) -> StoredReport | None:
        path = self._path(report_id)
        if path is None or not path.exists():
            return None
        return StoredReport.model_validate_json(path.read_text(encoding="utf-8"))

    def list(self, corp: str | None = None, year: int | None = None, limit: int = 50) -> list[ReportSummary]:
        out = []
        for path in sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                r = StoredReport.model_validate_json(path.read_text(encoding="utf-8"))
            except ValueError:
                continue                                      # 형식이 깨진 파일은 목록에서 건너뜀
            f = r.result.filing if r.result else None
            if corp and corp not in (r.corp, f and f.corp_code, f and f.corp_name):
                continue
            if year and r.year != year:
                continue
            sev: dict[str, int] = {}
            for x in (r.result.findings if r.result else []):
                sev[x.severity] = sev.get(x.severity, 0) + 1
            out.append(ReportSummary(report_id=r.report_id, status=r.status, corp=r.corp,
                                     corp_name=f.corp_name if f else None, year=r.year,
                                     rcept_no=f.rcept_no if f else None, finished_at=r.finished_at,
                                     catalog_version=r.result.catalog_version if r.result else None,
                                     findings=sum(sev.values()), by_severity=sev))
            if len(out) >= limit:
                break
        return out

    def checked_rcept_nos(self, with_prior: bool = True) -> set[str]:
        """검사를 끝낸(완료) 공시의 접수번호들 — 감시가 같은 공시를 다시 검사하지 않게 (6-1b).
        실패한 검사는 넣지 않는다 → 다음 감시 때 다시 시도.
        with_prior=True 면 전년도 비교까지 요청한 검사만 센다 — 전년도 없이 한 번 돌린 검사로 감시가 끝나면
        X05·X09 경보를 놓친다 (E14: 삼성전자 2025, X09 2건)."""
        out = set()
        for path in self.dir.glob("*.json") if self.dir.exists() else []:
            try:
                r = StoredReport.model_validate_json(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            # 전년도까지 요구하면: 전년도를 실제로 썼거나, DART 에 정말 없을 때만 '완료'. 받기·읽기 실패는 다시 시도 [E15]
            prior_ok = r.with_prior and r.result is not None and r.result.prior_status in ("사용", "DART 에 없음")
            if r.status == "완료" and r.result and (prior_ok or not with_prior):
                out.add(r.result.filing.rcept_no)
        return out
