"""후보 검색용 택소노미 사전 (7-2).

- 요소 목록·기간 유형(시점/기간)·차대: 공시가 참조하는 DART 택소노미 xsd (Arelle 캐시에 있음)
- 한국어 라벨: DART 는 ifrs-full 요소의 한국어 라벨 파일을 따로 주지 않아서, **다른 회사들의 공시**에 들어 있는
  표준 라벨을 모아 만든다. 평가할 회사 자신의 공시는 빼야 답이 새지 않는다 (leave-one-company-out).
- 회사 확장요소(entity…)는 후보에 넣지 않는다 — 남의 회사 확장요소를 추천하는 건 틀린 일이므로.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

XSD = "{http://www.w3.org/2001/XMLSchema}"
XBRLI = "{http://www.xbrl.org/2003/instance}"
CACHE = Path(".arelle_cache/http/dart.fss.or.kr/Resource/Taxonomy/ifrs/2024-06-30")
SCHEMAS = {"ifrs-full": CACHE / "full_ifrs/full_ifrs-cor_2021-03-24.xsd", "dart": CACHE / "dart_2024-06-30.xsd"}


@dataclass(frozen=True)
class Element:
    qname: str
    period_type: str        # instant / duration
    balance: str            # debit / credit / ""
    abstract: bool
    is_member: bool         # 구성원(도메인 멤버) 인가
    item_type: str = ""     # monetaryItemType / sharesItemType / dateItemType … — 금액 칸에 날짜 요소를 추천하지 않게


def load_elements(schemas: dict[str, Path] = SCHEMAS) -> dict[str, Element]:
    out = {}
    for prefix, path in schemas.items():
        if not path.exists():
            continue
        for el in ElementTree.parse(path).getroot().iter(XSD + "element"):
            name = el.get("name")
            if not name:
                continue
            q = f"{prefix}:{name}"
            out[q] = Element(qname=q, period_type=el.get(XBRLI + "periodType", ""),
                             balance=el.get(XBRLI + "balance", ""), abstract=el.get("abstract") == "true",
                             is_member=name.endswith("Member") and "domainItemType" in (el.get("type") or ""),
                             item_type=(el.get("type") or "").split(":")[-1])
    return out


def is_standard(qname: str) -> bool:
    return qname.split(":")[0] in ("ifrs-full", "dart")


def type_fits(item_type: str, unit: str) -> bool:
    """칸의 단위와 요소의 자료형이 맞는가 (원화 칸 ↔ 금액형, 주식 수 ↔ 주식형, 비율 ↔ 비율·소수형)."""
    unit = (unit or "").upper()
    if unit == "SHARES":
        return "shares" in item_type
    if unit == "PURE":
        return any(t in item_type for t in ("pure", "decimal", "percent"))
    if unit.endswith("EPS"):
        return "perShare" in item_type
    return "monetary" in item_type
