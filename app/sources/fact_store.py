"""
app/sources/fact_store.py — 읽은 FactSet 을 JSON 파일로 저장하고 다시 불러온다 [② 읽기 층, 1-3]

왜?
  Arelle 로 읽기는 수십 초 + 인터넷(택소노미)이 필요하다. 한 번 읽은 결과를 저장해 두면
  ③ 검사(규칙 엔진)는 이 파일만 읽어 몇 초 안에, 인터넷 없이 돌아간다.

저장 위치: data/facts/{원본 zip 이름}.facts.json   (data/ 는 저장소에 안 올라감)

무엇을 같이 저장하나
  - format_version : 저장 형식 버전. 모델(Fact 칸)이 바뀌면 올려서, 옛 형식 파일을 잘못 읽지 않게 한다
  - arelle_version : 어떤 버전의 Arelle 로 읽었나 (재수행 기록)
  - report         : 읽을 때 빠진 값 이유별 개수 (LoadReport 요약)
  - factset        : 출처(FilingRef: 접수번호·원본 지문 sha256) + 숫자 전체

JSON 으로 바꾸는 규칙은 Pydantic 이 맡는다: Decimal → "566942110000000"(글자, 정밀도 보존), date → "2025-12-31".
불러올 때 같은 모델로 다시 검사하므로, 파일이 손상되거나 손으로 고쳐져 이상한 값이 생기면 바로 에러가 난다.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from app.models import FactSet

FORMAT_VERSION = 1


class StoredFactSet(BaseModel):
    format_version: int
    created_at: str
    arelle_version: str
    report: dict
    factset: FactSet


class StaleFactsError(Exception):
    """저장 파일이 지금의 원본 zip 이나 저장 형식과 맞지 않음 → 다시 만들어야 함."""


def facts_path(zip_path: Path, facts_dir: Path) -> Path:
    return facts_dir / f"{zip_path.stem}.facts.json"


def mirrored_facts_path(zip_path: Path, raw_dir: Path, facts_dir: Path) -> Path:
    """원본 zip 의 숫자 파일 위치 — 원본의 하위 폴더를 그대로 따라간다 (data/raw/versions/x.zip → data/facts/versions/).
    읽기(build_facts)와 검사(pipeline)가 반드시 이 함수 하나로 위치를 정한다 [E14: 둘이 달라 정정본 검사 실패]."""
    try:
        sub = zip_path.resolve().parent.relative_to(raw_dir.resolve())
    except ValueError:
        sub = Path()
    return facts_path(zip_path, facts_dir / sub)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(factset: FactSet, report_summary: dict, path: Path, arelle_version: str) -> Path:
    stored = StoredFactSet(format_version=FORMAT_VERSION, created_at=datetime.now().isoformat(timespec="seconds"),
                           arelle_version=arelle_version, report=report_summary, factset=factset)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stored.model_dump_json(indent=1), encoding="utf-8")
    return path


def load(path: Path, zip_path: Path | None = None) -> StoredFactSet:
    """저장 파일을 불러온다. zip_path 를 주면 원본 지문이 같은지도 확인 (원본이 바뀌었으면 거절)."""
    stored = StoredFactSet.model_validate_json(path.read_text(encoding="utf-8"))
    if stored.format_version != FORMAT_VERSION:
        raise StaleFactsError(f"저장 형식 v{stored.format_version} ≠ 현재 v{FORMAT_VERSION} — 다시 만드세요 (--force)")
    if zip_path is not None and zip_path.exists():
        actual = sha256_of(zip_path)
        if actual != stored.factset.filing.sha256:
            raise StaleFactsError(f"원본 zip 지문이 저장 당시와 다릅니다 ({actual[:12]}… ≠ "
                                  f"{stored.factset.filing.sha256[:12]}…) — 원본이 바뀌었으니 다시 만드세요")
    return stored
