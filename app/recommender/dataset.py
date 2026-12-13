"""7-2 데이터셋: 제출된 XBRL 에서 '유형자산 변동표'의 칸을 꺼내, 사람이 보는 모양(행 라벨·열 라벨·값)과
정답 태그(요소·구성원)로 나눈다. 추천기에는 앞쪽만 보여 주고, 뒤쪽은 채점에만 쓴다.

왜 이렇게: 실제 일에서 태깅 담당자가 보는 건 '표의 글자와 숫자'뿐이다. 정답 태그를 입력에 섞으면
평가가 부풀려지므로, 입력(Cell.row_label 등)과 정답(Cell.gold_*)을 같은 객체 안에서도 이름으로 분리해 둔다.
"""

from __future__ import annotations

import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from xml.etree import ElementTree

from app.models import Fact, FactSet
from app.sources.presentation import LINK, XL, _arcs, _qname

PPE_AXIS = "ifrs-full:ClassesOfPropertyPlantAndEquipmentAxis"
STD = "http://www.xbrl.org/2003/role/label"


@dataclass
class Cell:
    """표의 칸 하나. 앞쪽은 사람이 보는 것(입력), gold_ 로 시작하는 건 정답(채점용)."""
    company: str
    rcept_no: str
    scope: str                      # 연결/별도
    period_kind: str                # instant(잔액) / duration(증감)
    row_label: str                  # 표에 찍힌 행 이름 (회사가 붙인 표시 라벨)
    col_label: str                  # 열 이름 (구성원 라벨, 여러 개면 ' / ')
    value: str
    unit: str
    gold_concept: str
    gold_dims: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    period: str = ""                # '2025-12-31' 또는 '2025-01-01~2025-12-31' (7-4: 기초·기말을 날짜로 구분해 중복 태그 검사)

    @property
    def gold_member(self) -> str:
        return dict(self.gold_dims).get(PPE_AXIS, "")

    def to_json(self) -> dict:
        d = asdict(self)
        d["gold_dims"] = [list(x) for x in self.gold_dims]
        return d


def clean(label: str) -> str:
    """구성원 표준 라벨의 꼬리표 '[구성요소]' 는 표에 찍히지 않으므로 뗀다."""
    return label.replace(" [구성요소]", "").replace("[구성요소]", "").strip()


def labels_by_role(z: zipfile.ZipFile) -> dict[str, dict[str, str]]:
    """concept → {라벨 역할: 글자}. 표에 찍히는 글자는 preferredLabel 역할(기초·기말·간략 등)을 따른다."""
    name = next((n for n in z.namelist() if n.endswith("_lab-ko.xml")), None)
    if name is None:
        return {}
    out: dict[str, dict[str, str]] = {}
    for lk in ElementTree.fromstring(z.read(name)).iter(LINK + "labelLink"):
        locs = {l.get(XL + "label"): _qname(l.get(XL + "href")) for l in lk.iter(LINK + "loc")}
        texts = {lab.get(XL + "label"): (lab.get(XL + "role", STD), (lab.text or "").strip())
                 for lab in lk.iter(LINK + "label")}
        for arc in lk.iter(LINK + "labelArc"):
            c, t = locs.get(arc.get(XL + "from")), texts.get(arc.get(XL + "to"))
            if c and t:
                out.setdefault(c, {}).setdefault(t[0], t[1])
    return out


def _ppe_role(arcs: dict, concepts: set[str], axis: str = PPE_AXIS) -> str | None:
    """변동표 = 그 축(유형자산·충당부채 …)이 들어 있고, 칸의 계정이 가장 많이 들어 있는 표."""
    best, score = None, 0
    for role, rows in arcs.items():
        nodes = {c for p, c, _, _ in rows} | {p for p, _, _, _ in rows}
        if axis not in nodes:
            continue
        s = len(nodes & concepts)
        if s > score:
            best, score = role, s
    return best


def _row_label(concept: str, kind: str, role_rows: list, labels: dict) -> str:
    """그 표에서 concept 을 가리키는 화살표의 preferredLabel 로 표에 찍힌 글자를 고른다.
    잔액(instant)이 기초·기말 두 줄로 나오면 이번 칸(당기말)은 '기말' 쪽."""
    prefs = [pl for p, c, _, pl in role_rows if c == concept]
    if kind == "instant":
        prefs = sorted(prefs, key=lambda pl: ("periodEnd" not in pl, "periodStart" in pl))
    lab = labels.get(concept, {})
    for pl in prefs:
        if pl and lab.get(pl):
            return lab[pl]
    return lab.get(STD) or concept.split(":")[1]


def cells_from(zip_path: Path, factset: FactSet, axis: str = PPE_AXIS) -> list[Cell]:
    """이번 사업연도(당기)의 그 축(기본: 유형자산)이 달린 숫자 칸 전부."""
    fy = factset.filing.fiscal_year
    facts = [f for f in factset.facts
             if any(a == axis for a, _ in f.other_dims) and f.period.end.year == fy]
    if not facts:
        return []
    with zipfile.ZipFile(zip_path) as z:
        arcs, labels = _arcs(z), labels_by_role(z)
    role = _ppe_role(arcs, {f.concept for f in facts}, axis)
    role_rows = arcs.get(role, []) if role else []
    out = []
    for f in facts:
        cols = " / ".join(clean(labels.get(m, {}).get(STD) or m.split(":")[1]) for _, m in f.other_dims)
        out.append(Cell(company=factset.filing.corp_name, rcept_no=factset.filing.rcept_no, scope=f.scope,
                        period_kind=f.period.kind, row_label=_row_label(f.concept, f.period.kind, role_rows, labels),
                        col_label=cols, value=str(f.value), unit=f.unit,
                        gold_concept=f.concept, gold_dims=tuple(f.other_dims),
                        period=f"{f.period.start}~{f.period.end}" if f.period.start else str(f.period.end)))
    return out


def standard_labels(zip_path: Path) -> dict[str, str]:
    """공시 하나에 들어 있는 '표준 라벨'(role/label) — 후보 검색의 라벨 사전을 만들 때 쓴다."""
    with zipfile.ZipFile(zip_path) as z:
        return {c: d[STD] for c, d in labels_by_role(z).items() if STD in d}


def _f(fact: Fact) -> str:   # 디버그용
    return f"{fact.concept} {fact.other_dims} {fact.period}"
