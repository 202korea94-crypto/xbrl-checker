"""
app/api/jobs.py — 검사 요청을 줄에 세워 하나씩 처리한다 [⑤ 창구 층, 4-2]

왜 '요청 → 바로 결과'가 아니라 '요청 → 접수번호 → 나중에 결과'인가?
  - 처음 보는 공시는 DART 받기 + Arelle 읽기에 30초~몇 분이 걸린다. 그동안 연결을 붙잡고 있으면
    n8n 같은 호출 쪽이 시간 초과로 끊기기 쉽다.
  - 그래서 POST /validate 는 바로 접수번호(job_id)만 돌려주고, 일꾼(worker) 하나가 줄에서 꺼내 처리한다.
    호출 쪽은 GET /jobs/{job_id} 로 상태(대기·진행·완료·실패)를 확인한다.
  - 일꾼이 하나뿐이라 Arelle 이 동시에 여러 개 돌지 않는다 (PC 부담·세션 제약 해결).
  - 같은 회사·연도를 이미 기다리거나 처리 중이면 새로 줄 세우지 않고 그 접수번호를 돌려준다 (중복 방지).

끝난 작업은 on_done 으로 넘겨 파일로 남긴다(4-3, app/api/store.py). 대기·진행 상태는 메모리에만 있다.
"""

from __future__ import annotations

import queue
import threading
import uuid
from datetime import datetime
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from app.engine.results import Report
from app.service.pipeline import Pipeline, PipelineError

Status = Literal["대기", "진행", "완료", "실패"]


class Job(BaseModel):
    job_id: str
    query: str
    year: int
    with_prior: bool
    refresh: bool
    rcept_no: str | None = None        # 정해진 공시만 검사 (n8n 감시가 찾은 정정본 등, 6-1b)
    status: Status = "대기"
    step: str = ""
    created_at: str
    finished_at: str | None = None
    error: str | None = None
    notes: list[str] = []
    report: Report | None = None


class JobQueue:
    def __init__(self, pipeline: Pipeline, on_done: Callable[[Job], None] | None = None):
        self.pipeline = pipeline
        self.on_done = on_done              # 끝난 작업(완료·실패)을 넘겨받는 곳 — 파일 저장 (4-3)
        self.jobs: dict[str, Job] = {}
        self._q: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    def start(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._loop, name="validate-worker", daemon=True)
            self._worker.start()

    def submit(self, query: str, year: int, with_prior: bool = True, refresh: bool = False,
               rcept_no: str | None = None) -> tuple[Job, bool]:
        """(작업, 새로 줄 세웠는가). 같은 요청이 이미 대기·진행 중이면 그 작업을 돌려준다."""
        with self._lock:
            for job in self.jobs.values():
                if (job.query, job.year, job.with_prior, job.rcept_no) == (query, year, with_prior, rcept_no) \
                        and job.status in ("대기", "진행"):
                    return job, False
            job = Job(job_id=uuid.uuid4().hex[:12], query=query, year=year, with_prior=with_prior, refresh=refresh,
                      rcept_no=rcept_no, created_at=datetime.now().isoformat(timespec="seconds"))
            self.jobs[job.job_id] = job
        self._q.put(job.job_id)
        return job, True

    def wait(self, job_id: str, seconds: float) -> Job | None:
        """끝날 때까지 최대 seconds 초 기다림 (n8n 이 '요청 → 결과'를 호출 두 번으로 끝내게) [6-1]."""
        import time
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            job = self.jobs.get(job_id)
            if job is None or job.status in ("완료", "실패"):
                return job
            time.sleep(0.5)
        return self.jobs.get(job_id)

    def position(self, job_id: str) -> int:
        """대기 줄에서 몇 번째인가 (0 = 진행 중이거나 끝남)."""
        waiting = [j for j in self.jobs.values() if j.status == "대기"]
        waiting.sort(key=lambda j: j.created_at)
        ids = [j.job_id for j in waiting]
        return ids.index(job_id) + 1 if job_id in ids else 0

    def _loop(self) -> None:
        while True:
            job = self.jobs[self._q.get()]
            job.status = "진행"
            try:
                report, notes = self.pipeline.validate(job.query, job.year, job.with_prior, job.refresh,
                                                       step=lambda s: setattr(job, "step", s), rcept_no=job.rcept_no)
                job.report, job.notes, job.status = report, notes, "완료"
            except PipelineError as e:
                job.error, job.status = str(e), "실패"
            except Exception as e:                       # 예상 못 한 오류도 일꾼은 죽지 않고 다음 일을 받는다
                job.error, job.status = f"예상하지 못한 오류: {type(e).__name__}: {e}", "실패"
            finally:
                job.finished_at = datetime.now().isoformat(timespec="seconds")
                if self.on_done:
                    try:
                        self.on_done(job)
                    except Exception as e:           # 저장이 실패해도 결과는 메모리에 남고 일꾼은 계속 일한다
                        job.notes.append(f"결과 파일 저장 실패: {type(e).__name__}: {e}")
                self._q.task_done()
