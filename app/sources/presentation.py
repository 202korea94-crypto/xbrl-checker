"""
app/sources/presentation.py — 숫자 하나가 공시의 '어느 표, 어느 행'에 있는지 표 모양으로 꺼낸다 [5-2]

왜?
  - 결과 화면이 근거 숫자만 보여 주면 회계사도 판단하기 어렵다 (부호 반대 검토에서 사용자 피드백:
    "재무제표 형식으로 줘야지"). 문제의 숫자를 그 표의 앞뒤 행과 함께 보여 줘야 검산·판단이 된다.
  - XBRL 공시에는 '표시 링크베이스(_pre.xml)'가 있다: 표의 이름(role), 행의 순서와 들여쓰기(부모→자식),
    괄호로 보이게 할지(음수 라벨, negatedLabel)까지 회사가 정해 둔 파일. 이걸 읽으면 원래 표 모양을 다시 그릴 수 있다.

어떤 열(값)을 보여 주나
  - 문제의 숫자와 같은 context(= 같은 연결/별도·기간·조건, 즉 표의 같은 열)의 값.
  - 증감표의 '기초' 행(periodStart 라벨)은 그 기간 시작 시점의 값.

Arelle 없이 zip 안의 xml 만 읽는다 (가볍고 빠름 — 화면에서 행을 누를 때마다 부르므로).
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree

from app.models import Fact, FactSet

LINK = "{http://www.xbrl.org/2003/linkbase}"
XL = "{http://www.w3.org/1999/xlink}"
STATEMENT_NAMES = {"D1": "재무상태표", "D2": "재무상태표", "D3": "손익계산서", "D4": "포괄손익계산서",
                   "D5": "현금흐름표", "D6": "자본변동표", "D7": "현금흐름표"}


@dataclass
class Row:
    concept: str
    label: str
    depth: int
    value: str | None          # XBRL 에 입력된 값 (원 단위 문자열), 없으면 None
    negated: bool              # 괄호로 보이게 설정된 행인가 (음수 라벨)
    flagged: bool              # 문제의 숫자인가
    period_start: bool = False


@dataclass
class Table:
    role: str                  # 예: D210005
    title: str                 # 예: [D210005] 재무상태표 - 별도
    rows: list[Row] = field(default_factory=list)
    trimmed: bool = False
    unit: str = ""             # 이 열의 단위 (KRW·PURE·SHARES…) — 같은 단위 값만 보여 준다


def _qname(href: str) -> str:
    local = href.split("#", 1)[1]
    prefix, name = local.split("_", 1)          # ifrs-full_Assets → ifrs-full:Assets, entity00126380_X → entity…:X
    return f"{prefix}:{name}"


def _role_titles(z: zipfile.ZipFile) -> dict[str, str]:
    xsd = next((n for n in z.namelist() if n.endswith(".xsd")), None)
    if xsd is None:
        return {}
    titles = {}
    for rt in ElementTree.fromstring(z.read(xsd)).iter(LINK + "roleType"):
        d = rt.findtext(LINK + "definition")
        if d:
            titles[rt.get("roleURI")] = d.split(" | ")[0]          # '[D822430] 4. 범주별 금융상품 | English' → 한국어만
    return titles


def _labels(z: zipfile.ZipFile) -> dict[str, str]:
    """한국어 표준 라벨 — 값이 없는 소제목 행(Abstract)도 이름이 보이게."""
    name = next((n for n in z.namelist() if n.endswith("_lab-ko.xml")), None)
    if name is None:
        return {}
    root = ElementTree.fromstring(z.read(name))
    out: dict[str, str] = {}
    for lk in root.iter(LINK + "labelLink"):
        locs = {l.get(XL + "label"): _qname(l.get(XL + "href")) for l in lk.iter(LINK + "loc")}
        texts = {}
        for lab in lk.iter(LINK + "label"):
            if lab.get(XL + "role", "").endswith("/role/label"):
                texts[lab.get(XL + "label")] = (lab.text or "").strip()
        for arc in lk.iter(LINK + "labelArc"):
            c, t = locs.get(arc.get(XL + "from")), texts.get(arc.get(XL + "to"))
            if c and t and c not in out:
                out[c] = t
    return out


def _arcs(z: zipfile.ZipFile) -> dict[str, list[tuple[str, str, float, str]]]:
    """role → [(부모, 자식, 순서, preferredLabel)]."""
    name = next(n for n in z.namelist() if n.endswith("_pre.xml"))
    out: dict[str, list] = {}
    for lk in ElementTree.fromstring(z.read(name)).iter(LINK + "presentationLink"):
        locs = {l.get(XL + "label"): _qname(l.get(XL + "href")) for l in lk.iter(LINK + "loc")}
        rows = out.setdefault(lk.get(XL + "role"), [])
        for a in lk.iter(LINK + "presentationArc"):
            rows.append((locs[a.get(XL + "from")], locs[a.get(XL + "to")], float(a.get("order") or 0),
                         a.get("preferredLabel") or ""))
    return out


def _role_code(role_uri: str) -> str:
    m = re.search(r"role-(D\d+[a-z]?)", role_uri)
    return m.group(1) if m else role_uri.rsplit("/", 1)[-1]


def _title(role_uri: str, code: str, titles: dict[str, str]) -> str:
    if role_uri in titles:
        return titles[role_uri]
    kind = STATEMENT_NAMES.get(code[:2], "주석")
    scope = " - 별도" if code.endswith("5") and code[:2] in STATEMENT_NAMES else (" - 연결" if code[:2] in STATEMENT_NAMES else "")
    return f"[{code}] {kind}{scope}"


BS_ANCHORS = {"ifrs-full:Assets", "ifrs-full:Liabilities", "ifrs-full:Equity", "ifrs-full:CashAndCashEquivalents"}


def prev_balance_date(facts_by: dict[str, list[Fact]], target: Fact) -> date | None:
    """target 기말 바로 앞의 재무상태표 기말 (같은 연결/별도). 시점형 숫자의 '기초' = 이 날의 금액."""
    ends = {f.period.end for c in BS_ANCHORS for f in facts_by.get(c, [])
            if f.scope == target.scope and f.period.kind == "instant" and f.period.end < target.period.end}
    return max(ends) if ends else None


def _value(facts_by: dict[str, list[Fact]], concept: str, target: Fact, start: bool) -> str | None:
    """표의 같은 열: 같은 연결/별도·조건(dims), 같은 기간. '기초' 행은 기간 시작 시점.
    target 이 시점형(instant)이면 시작일이 없으므로 '기초' = 직전 재무상태표 기말의 금액 [E15].
    (예전엔 기말 값을 그대로 가져와 금양 재무활동 부채 기초가 기말과 똑같이 보였음) 못 찾으면 None — 화면에 '확인 불가'."""
    if start:
        when = ([target.period.start, target.period.start - timedelta(days=1)] if target.period.start
                else [d for d in [prev_balance_date(facts_by, target)] if d])
        for f in facts_by.get(concept, []):
            if (f.scope == target.scope and f.other_dims == target.other_dims and f.unit == target.unit
                    and f.period.kind == "instant" and f.period.end in when):
                return str(f.value)
        return None
    for f in facts_by.get(concept, []):
        if f.scope != target.scope or f.other_dims != target.other_dims or f.unit != target.unit:
            continue
        if f.period.end == target.period.end and (f.period.kind == "instant" or f.period.start == target.period.start):
            return str(f.value)
    return None


def _load(zip_path: Path, factset: FactSet, concept: str, context_id: str):
    target = next((f for f in factset.facts if f.concept == concept and f.context_id == context_id), None)
    if target is None:
        return None
    facts_by: dict[str, list[Fact]] = {}
    for f in factset.facts:
        facts_by.setdefault(f.concept, []).append(f)
    with zipfile.ZipFile(zip_path) as z:
        arcs, titles, labels = _arcs(z), _role_titles(z), _labels(z)
    labels |= {f.concept: f.label for f in factset.facts if f.label}
    return target, facts_by, arcs, titles, labels


def _ranked_roles(target: Fact, facts_by, arcs, concept: str) -> list[str]:
    """concept 이 들어 있는 표(role)들을 '좋은 순서'로: 연결/별도가 맞고, 같은 열에 값이 많이 채워지는 표가 앞."""
    def scope_ok(role: str) -> bool:
        """재무제표 본문 표는 연결/별도가 반드시 맞아야 한다 (코드 끝 5 = 별도). 주석은 둘 다 담으므로 통과.
        [E15] 예전엔 점수로만 써서, 두 해 공통 표를 고를 때 별도 경보에 연결 표가 열렸음 (금양·SNT홀딩스)."""
        code = _role_code(role)
        return code[:2] not in STATEMENT_NAMES or (code.endswith("5") == (target.scope == "별도"))

    def filled(role: str) -> int:
        kids = {c for p, c, _, _ in arcs[role]}
        return sum(1 for c in kids if _value(facts_by, c, target, False) is not None)

    roles = [r for r, rows in arcs.items() if any(c == concept for _, c, _, _ in rows) and scope_ok(r)]
    return sorted(roles, key=filled, reverse=True)


def candidate_roles(zip_path: Path, factset: FactSet, concept: str, context_id: str) -> list[str]:
    """이 숫자를 보여 줄 수 있는 표의 코드들 (좋은 순서). 두 해 공시에서 '같은 표'를 고를 때 쓴다 [6-3]."""
    loaded = _load(zip_path, factset, concept, context_id)
    if loaded is None:
        return []
    target, facts_by, arcs, _, _ = loaded
    return [_role_code(r) for r in _ranked_roles(target, facts_by, arcs, concept)]


def table_for(zip_path: Path, factset: FactSet, concept: str, context_id: str, max_rows: int = 16,
              role_code: str | None = None) -> Table | None:
    """concept 이 들어 있는 표(role)를 골라, 그 표의 같은 묶음(부모 아래) 행들을 값과 함께.
    role_code 를 주면 그 표로 (두 해 공시를 같은 표로 비교하려고, 6-3). 없으면 가장 좋은 표."""
    loaded = _load(zip_path, factset, concept, context_id)
    if loaded is None:
        return None
    target, facts_by, arcs, titles, labels = loaded
    ranked = _ranked_roles(target, facts_by, arcs, concept)
    if not ranked:
        return None
    role = next((r for r in ranked if _role_code(r) == role_code), ranked[0])
    rows = arcs[role]
    children: dict[str, list[tuple[float, str, str]]] = {}
    for p, c, o, pl in rows:
        children.setdefault(p, []).append((o, c, pl))
    parent = next(p for p, c, _, _ in rows if c == concept)

    out: list[Row] = []

    def walk(node: str, depth: int) -> None:
        for _, c, pl in sorted(children.get(node, [])):
            start = "periodStart" in pl
            out.append(Row(concept=c, label=labels.get(c) or c.split(":")[1], depth=depth,
                           value=_value(facts_by, c, target, start), negated="negated" in pl.lower(),
                           flagged=(c == concept and not start), period_start=start))
            if depth < 2:
                walk(c, depth + 1)

    walk(parent, 0)
    # 빈 행·빈 소제목 정리 — 단 '기초' 행은 비어도 남긴다 (숨기면 롤포워드가 맞아 보일 수 있음, E15)
    out = [r for r in out if r.value is not None or r.flagged or r.period_start or children.get(r.concept)]
    table = Table(role=_role_code(role), title=_title(role, _role_code(role), titles), rows=out, unit=target.unit)
    idx = next((i for i, r in enumerate(out) if r.flagged), 0)
    if len(out) > max_rows:                                    # 긴 표는 문제의 행 앞뒤만
        lo = max(0, min(idx - max_rows // 2, len(out) - max_rows))
        table.rows, table.trimmed = out[lo:lo + max_rows], True
    return table


def common_role(candidates: list[list[str]]) -> str | None:
    """여러 공시의 후보 표 목록에서 모두에 있는 표 중 순위 합이 가장 좋은 것. 없으면 None.
    (삼성전자 자기주식 취득: 한 해는 자본변동표, 다른 해는 현금흐름표가 골라져 비교가 어긋났음 — 사용자 검토)"""
    lists = [c for c in candidates if c]
    if len(lists) < 2:
        return None
    shared = set(lists[0]).intersection(*lists[1:])
    if not shared:
        return None
    return min(shared, key=lambda code: sum(c.index(code) for c in lists))
