"""
app/service/pipeline.py — 공시 하나를 받아 읽고 검사하는 전체 흐름 [4-2]

  ① 받기  : data/raw/ 에 이미 받은 공시가 있으면 그대로, 없으면 DART 에서 (인증키 필요)
  ② 읽기  : data/facts/ 에 이미 읽은 숫자가 있으면 그대로, 없으면 Arelle 로 읽기 — '별도 프로세스'로 실행
  ③ 검사  : 규칙 목록 전체 (전년도 공시도 같은 방식으로 준비되면 X05·X09 포함)

왜 Arelle 을 별도 프로세스(subprocess)로 돌리나?
  - Arelle 은 한 프로세스 안에서 세션을 하나만 열 수 있다(0-4). 서버 프로세스 안에서 돌리면 요청이 겹칠 때 충돌한다.
  - 공시마다 새 프로세스를 띄우면 그 제약이 아예 사라지고, Arelle 이 멈추거나 메모리를 많이 써도 서버는 멀쩡하다.
  - 대신 동시에 여러 개를 띄우면 PC 가 버겁다 → 일을 '줄'에 세워 하나씩 처리한다 (app/api/jobs.py).

받기·읽기 함수는 바꿔 끼울 수 있다(fetcher, builder) → 테스트에서는 DART·Arelle 없이 흐름만 검사.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.engine.checks import run
from app.engine.results import Report
from app.models import FactSet
from app.rules.loader import Catalog
from app.settings import ROOT, get_settings
from app.sources import fact_store

FACTS_DIR = ROOT / "data" / "facts"
Step = Callable[[str], None]          # 진행 단계 알림 ("받기", "읽기", "검사")


class PipelineError(Exception):
    """사람에게 보여 줄 수 있는 실패 (인증키 없음, 공시 없음, Arelle 실패 등). 키·주소는 넣지 않는다.
    absent=True 는 'DART 에 그 공시가 정말 없음'(신규 상장 등) — 다시 해도 같은 결과. False 는 받기·읽기 실패(재시도 대상)."""

    def __init__(self, message: str, absent: bool = False):
        super().__init__(message)
        self.absent = absent


# 전년도 공시 상태 [E15] — 감시가 '검사 완료'로 셀 수 있는지 가르는 기준
PRIOR_USED, PRIOR_ABSENT, PRIOR_FAILED, PRIOR_OFF = "사용", "DART 에 없음", "받기·읽기 실패", "요청 안 함"


@dataclass
class Prepared:
    factset: FactSet
    zip_path: Path
    notes: list[str] = field(default_factory=list)


def find_local_zip(query: str, year: int, raw_dir: Path) -> Path | None:
    """이미 받은 공시 찾기: data/raw/*.json 기록의 종목코드·고유번호·회사명과 맞춰 본다."""
    q = query.strip()
    for meta_path in sorted(raw_dir.glob(f"*_{year}_*.json"), reverse=True):     # 최신 접수번호부터
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        corp = meta.get("corp", {})
        if q in (corp.get("stock_code"), corp.get("corp_code"), corp.get("corp_name")) and meta.get("fiscal_year") == year:
            zip_path = raw_dir / meta["zip_file"]
            if zip_path.exists():
                return zip_path
    return None


def find_zip_by_rcept(rcept_no: str, raw_dir: Path) -> Path | None:
    """접수번호로 정확히 그 공시의 원본 찾기 (정정 버전 폴더 포함)."""
    hits = sorted(raw_dir.rglob(f"*_{rcept_no}.zip")) if re.fullmatch(r"\d{14}", rcept_no) else []
    return hits[0] if hits else None


def default_fetcher(query: str, year: int, rcept_no: str | None = None) -> Path:
    """DART 에서 받기 (scripts.fetch 재사용). 인증키가 없으면 사람이 읽을 수 있는 실패로.
    rcept_no 가 있으면 바로 그 공시를 받는다 (정정본을 발견했는데 원본을 검사하는 일이 없게, 6-1b)."""
    from app.sources.dart_client import DartError
    from scripts.fetch import fetch
    settings = get_settings()
    if not settings.has_dart_key():
        raise PipelineError("DART 인증키가 없어 새 공시를 받을 수 없습니다 (.env 의 DART_API_KEY). 이미 받은 공시만 검사 가능")
    try:
        meta = fetch(query, year, rcept_no=rcept_no)
    except DartError as e:
        raise PipelineError(str(e), absent=(e.status == "013")) from None    # 013 = 조회된 공시 없음
    except ValueError as e:
        raise PipelineError(str(e)) from None
    return settings.raw_dir / meta["zip_file"]


def default_builder(zip_path: Path) -> Path:
    """Arelle 로 읽기 — 별도 프로세스에서 scripts.build_facts 실행 (위 설명). 실패하면 출력 끝부분을 이유로."""
    out = fact_store.mirrored_facts_path(zip_path, get_settings().raw_dir, FACTS_DIR)
    # 출력을 파이프로 받으면 Windows 의 파이썬은 기본 글자 표(cp949)로 쓰려다 '—' 같은 글자에서 멈춘다 (5-1 실사용에서 발생).
    # 자식 프로세스가 UTF-8 로 쓰도록 지정하고, 우리도 UTF-8 로 읽는다.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    proc = subprocess.run([sys.executable, "-m", "scripts.build_facts", str(zip_path)], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    if proc.returncode != 0 or not out.exists():
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-3:]
        raise PipelineError("XBRL 읽기 실패: " + " / ".join(tail))
    return out


def check_identity(query: str, year: int, zip_path: Path, factset: FactSet) -> None:
    """읽은 공시가 요청한 회사·사업연도인가 (E14: GS건설 2024 + 삼성전자 접수번호 → 삼성전자 결과로 '완료').
    회사는 고유번호·회사명·종목코드 중 하나와 같아야 한다 (종목코드는 원본 옆 기록 json 에서)."""
    names = {factset.filing.corp_code, factset.filing.corp_name}
    meta_path = zip_path.with_suffix(".json")
    if meta_path.exists():
        corp = json.loads(meta_path.read_text(encoding="utf-8")).get("corp", {})
        names |= {corp.get("corp_code"), corp.get("corp_name"), (corp.get("stock_code") or "").strip()}
    if query.strip() not in names - {None, ""}:
        raise PipelineError(f"요청한 회사({query})와 읽은 공시의 회사({factset.filing.corp_name})가 다릅니다 — 검사하지 않음")
    if factset.filing.fiscal_year != year:
        raise PipelineError(f"요청한 사업연도({year})와 읽은 공시의 사업연도({factset.filing.fiscal_year})가 다릅니다 — 검사하지 않음")


class Pipeline:
    def __init__(self, catalog: Catalog, fetcher: Callable[[str, int], Path] = default_fetcher,
                 builder: Callable[[Path], Path] = default_builder, raw_dir: Path | None = None,
                 facts_dir: Path = FACTS_DIR):
        self.catalog, self.fetcher, self.builder = catalog, fetcher, builder
        self.raw_dir = raw_dir or get_settings().raw_dir
        self.facts_dir = facts_dir

    def prepare(self, query: str, year: int, refresh: bool, step: Step, rcept_no: str | None = None) -> Prepared:
        notes = []
        step("받기")
        if rcept_no:
            # 접수번호가 정해진 요청: 회사·연도로 '아무 버전'이나 고르지 않고 그 공시만 쓴다 (6-1b, 사용자 검토 E13)
            zip_path = find_zip_by_rcept(rcept_no, self.raw_dir)
            if zip_path is None:
                zip_path = self.fetcher(query, year, rcept_no)
            else:
                notes.append(f"이미 받은 공시 사용: {zip_path.name} (요청한 접수번호 그대로)")
        else:
            zip_path = None if refresh else find_local_zip(query, year, self.raw_dir)
            if zip_path is None:
                zip_path = self.fetcher(query, year)
            else:
                notes.append(f"이미 받은 공시 사용: {zip_path.name} (최신 정정 확인은 refresh=true)")
        step("읽기")
        facts_path = fact_store.mirrored_facts_path(zip_path, self.raw_dir, self.facts_dir)
        try:
            stored = fact_store.load(facts_path, zip_path) if facts_path.exists() else None
        except fact_store.StaleFactsError as e:
            notes.append(f"저장된 숫자를 다시 읽음: {e}")
            stored = None
        if stored is None:
            self.builder(zip_path)
            stored = fact_store.load(facts_path, zip_path)
        else:
            notes.append("이미 읽은 숫자 사용 (Arelle 생략)")
        return Prepared(stored.factset, zip_path, notes)

    def validate(self, query: str, year: int, with_prior: bool = True, refresh: bool = False,
                 step: Step = lambda s: None, rcept_no: str | None = None) -> tuple[Report, list[str]]:
        cur = self.prepare(query, year, refresh, step, rcept_no)
        # 마지막 안전장치 — 요청과 다른 공시를 읽었다면 검사하지 않고 실패로 (접수번호·회사·사업연도 모두)
        if rcept_no and cur.factset.filing.rcept_no != rcept_no:
            raise PipelineError(f"요청한 접수번호 {rcept_no} 가 아닌 {cur.factset.filing.rcept_no} 를 읽었습니다")
        check_identity(query, year, cur.zip_path, cur.factset)
        notes = list(cur.notes)
        prior, prior_status = None, PRIOR_OFF
        if with_prior:
            try:
                p = self.prepare(cur.factset.filing.corp_code, year - 1, refresh, step)
                prior, prior_status = p.factset, PRIOR_USED
                notes += [f"전년도: {n}" for n in p.notes]
            except PipelineError as e:
                # DART 에 정말 없으면(신규 상장 등) 그대로 끝, 받기·읽기 실패면 '실패'로 남겨 감시가 다시 시도하게 [E15]
                prior_status = PRIOR_ABSENT if e.absent else PRIOR_FAILED
                notes.append(f"전년도({year - 1}) 공시 없이 검사 ({prior_status}) — X05·X09 실행 안 함: {e}")
        step("검사")
        report = run(self.catalog, cur.factset, prior=prior)
        report.prior_status = prior_status
        return report, notes


def locate(rcept_no: str, raw_dir: Path | None = None, facts_dir: Path = FACTS_DIR) -> tuple[Path, Path] | None:
    """접수번호 → (원본 zip, 읽은 숫자 파일). 정정 버전 폴더(versions/)까지 찾는다. 결과 화면의 '표로 보기'용 [5-2]."""
    if not re.fullmatch(r"\d{14}", rcept_no or ""):
        return None
    raw_dir = raw_dir or get_settings().raw_dir
    zips = sorted(raw_dir.rglob(f"*_{rcept_no}.zip"))
    facts = sorted(facts_dir.rglob(f"*_{rcept_no}.facts.json"))
    return (zips[0], facts[0]) if zips and facts else None
