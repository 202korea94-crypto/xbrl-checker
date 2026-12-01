"""
app/sources/arelle_loader.py — XBRL zip 을 Arelle 로 읽어 FactSet(숫자 전체 + 출처)으로 바꾼다 [② 읽기 층, 1-2]

흐름
  zip ─▶ Arelle(택소노미까지 합쳐 해석) ─▶ Arelle 의 fact 하나하나 ─▶ to_fact() ─▶ Fact (app/models.py)

이 파일만 Arelle 을 안다. 엔진(③)은 Fact 만 보므로, 나중에 읽는 도구를 바꿔도 이 파일만 고치면 된다.

함정 메모 (1-2 에서 확인)
  Arelle 의 endDatetime / instantDatetime 은 '그날이 끝나는 순간' = 다음 날 0시 로 준다.
  (2024년 기간 → 2025-01-01 00:00). 그대로 쓰면 모든 기간이 하루씩 밀리므로,
  원본 기간 값(<instant>, <startDate>, <endDate>)을 그대로 읽는다.
"""

from __future__ import annotations

import collections
import json
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from app.models import Fact, FactSet, FilingRef, Period

CS_AXIS = "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"     # 연결/별도 축
SCOPE_BY_MEMBER = {"ifrs-full:ConsolidatedMember": "연결", "ifrs-full:SeparateMember": "별도"}


@dataclass
class LoadReport:
    """읽기 결과 요약 — 빠진 값이 있으면 '왜' 빠졌는지까지 남긴다 (조용히 버리지 않음)."""

    facts_total: int = 0
    numeric_total: int = 0
    converted: int = 0
    skipped: collections.Counter = field(default_factory=collections.Counter)     # 이유 → 개수
    skipped_examples: dict = field(default_factory=dict)                         # 이유 → 예시 1개
    arelle_errors: list = field(default_factory=list)                            # Arelle 이 낸 ERROR 메시지 (앞 몇 개)
    io_errors: int = 0                                                            # 택소노미 내려받기 실패

    def skip(self, reason: str, example: str) -> None:
        self.skipped[reason] += 1
        self.skipped_examples.setdefault(reason, example)


# ===== Arelle 객체 → 우리 모델 (Arelle 모델 객체의 속성만 사용 → 테스트에서는 흉내 낸 객체로 확인) =====
def period_of(context) -> Period:
    """원본 기간 값을 그대로 읽는다 (Arelle 의 *Datetime 은 다음 날 0시라 쓰지 않음)."""
    values = {child.localName: child.textValue.strip() for child in context.period.iterchildren()}
    if "instant" in values:
        return Period(kind="instant", end=date.fromisoformat(values["instant"][:10]))
    if "startDate" in values and "endDate" in values:
        return Period(kind="duration", start=date.fromisoformat(values["startDate"][:10]),
                      end=date.fromisoformat(values["endDate"][:10]))
    raise ValueError(f"지원하지 않는 기간 형식: {sorted(values)}")          # forever 등


def scope_and_dims(context) -> tuple[str | None, tuple[tuple[str, str], ...]]:
    """조건(차원)을 연결/별도(scope)와 나머지(other_dims)로 나눈다."""
    scope, others = None, []
    for dim_qname, dim_value in context.qnameDims.items():
        axis = str(dim_qname)
        member = str(dim_value.memberQname) if dim_value.isExplicit else str(dim_value.typedMember.textValue)
        if axis == CS_AXIS and member in SCOPE_BY_MEMBER:
            scope = SCOPE_BY_MEMBER[member]
        else:
            others.append((axis, member))
    return scope, tuple(sorted(others))


def to_fact(arelle_fact) -> Fact:
    """Arelle 숫자 fact 하나 → Fact. 값이 이상하면 Pydantic 이 ValidationError 를 낸다."""
    context = arelle_fact.context
    scope, others = scope_and_dims(context)
    concept = arelle_fact.concept
    return Fact(
        concept=str(arelle_fact.qname),
        label=concept.label(lang="ko") if concept is not None else None,
        scope=scope,
        other_dims=others,
        period=period_of(context),
        unit=arelle_fact.unitID,
        decimals=arelle_fact.decimals,          # '-6' / 'INF' 글자 → 모델이 변환
        value=arelle_fact.value,                # 원본 글자 그대로 → Decimal
        context_id=arelle_fact.contextID,
    )


def convert(arelle_facts, report: LoadReport) -> list[Fact]:
    """숫자만 Fact 로. 숫자가 아닌 것·빈 값·정의 없는 계정·형식 오류는 이유별로 세고 넘어간다."""
    facts = []
    for af in arelle_facts:
        report.facts_total += 1
        name = str(af.qname)
        if not af.isNumeric:
            report.skip("글자 값(숫자 아님)", name)
            continue
        report.numeric_total += 1
        if af.isNil:
            report.skip("빈 값(nil)", name)
            continue
        if af.concept is None:
            report.skip("계정 정의 없음(택소노미 누락?)", name)
            continue
        try:
            facts.append(to_fact(af))
            report.converted += 1
        except ValidationError as e:
            first = e.errors()[0]                           # 어느 칸이 왜 틀렸는지 (첫 줄 요약만으론 안 보임)
            report.skip("형식 오류", f"{name}: {'.'.join(map(str, first['loc']))} — {first['msg']}")
        except ValueError as e:
            report.skip("형식 오류", f"{name}: {e}")
    return facts


# ===== 출처(FilingRef): 0-2 에서 zip 옆에 남긴 기록(json) 에서 =====
def filing_ref_from_manifest(zip_path: Path) -> FilingRef:
    meta_path = zip_path.with_suffix(".json")
    if not meta_path.exists():
        raise FileNotFoundError(f"{meta_path.name} 이 없습니다. scripts.fetch 로 받은 zip 만 읽을 수 있습니다 (출처 추적용)")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return FilingRef(corp_code=meta["corp"]["corp_code"], corp_name=meta["corp"]["corp_name"],
                     fiscal_year=meta["fiscal_year"], rcept_no=meta["filing"]["rcept_no"], sha256=meta["sha256"])


# ===== 실제로 읽기 =====
def load_factset(zip_path: Path, cache_dir: Path, offline: bool = False) -> tuple[FactSet, LoadReport]:
    """zip 하나를 읽어 (FactSet, LoadReport). Arelle 은 여기 안에서만 열고 닫는다."""
    from arelle.api.Session import Session                 # Arelle 은 무거워서 실제로 읽을 때만 불러옴
    from arelle.RuntimeOptions import RuntimeOptions

    filing = filing_ref_from_manifest(zip_path)
    with zipfile.ZipFile(zip_path) as z:
        instance = next(n for n in z.namelist() if n.endswith(".xbrl"))
    options = RuntimeOptions(entrypointFile=f"{zip_path.resolve()}/{instance}", cacheDirectory=str(cache_dir),
                             internetConnectivity="offline" if offline else "online",
                             labelLang="ko", keepOpen=True)
    report = LoadReport()
    with Session() as session:                              # Arelle 은 한 프로세스에 한 세션만 (4-2 제약)
        session.run(options, logFileName="logToStructuredMessage")
        messages = session.get_log_messages()
        report.io_errors = sum(1 for m in messages if m.get("messageCode") == "IOerror")
        report.arelle_errors = [f"[{m.get('messageCode')}] {str(m.get('msg', ''))[:160]}"
                                for m in messages if m.get("levelname") == "ERROR"][:5]
        models = session.get_models()
        if not models:
            raise RuntimeError(f"Arelle 이 공시를 열지 못했습니다: {report.arelle_errors[:2]}")
        facts = convert(models[0].facts, report)            # 세션이 열려 있는 동안 변환 (닫히면 모델이 사라짐)
    return FactSet(filing=filing, facts=facts), report
