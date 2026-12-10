"""
app/evaluation/diff.py — 원본 공시와 정정 공시의 숫자 칸을 비교해 '실제로 고쳐진 칸' 목록(정답지)을 만든다 [④ 측정 층, 3-1b]

칸을 맞추는 기준 (= 같은 칸)
  계정 · 연결/별도 · 다른 조건(축=값) · 기간(시작·끝) · 단위 가 모두 같음.
  context_id 는 회사가 정정하면서 이름을 바꿀 수 있어 기준으로 쓰지 않는다 (기록만).

바뀐 칸의 종류 (정정공시 실측 유형과 같은 이름)
  부호     : 새 값 = -원래 값
  단위     : 10ⁿ 배 차이 (n ≠ 0) — 백만/천 원 단위 실수, 비율 34.8 → 0.348 등
  소액     : 1% 미만 차이 (오타·반올림)
  금액     : 그 밖의 값 변경 (행끼리 값이 뒤바뀜도 여기로 나옴)
  decimals : 값은 같고 반올림 자릿수 표시만 바뀜 (값도 바뀌면 값 쪽 종류 + decimals 표시)
  재태깅   : 같은 조건·기간·값인데 계정만 바뀜 (삭제 1 + 추가 1 의 짝)
  삭제     : 원본에만 있음 (잘못 붙은 칸)
  추가     : 정정본에만 있음 (빠졌던 칸)
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.models import Fact, FactSet

ChangeKind = Literal["부호", "단위", "소액", "금액", "decimals", "재태깅", "삭제", "추가", "기타"]


def cell_key(f: Fact) -> tuple:
    return (f.concept, f.scope, f.other_dims, f.period.kind, f.period.start, f.period.end, f.unit)


class Change(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: ChangeKind
    concept: str
    label: str | None
    new_concept: str | None = None       # 재태깅일 때 바뀐 계정
    scope: str | None
    body: bool                            # 재무제표 본문 칸인가 (아니면 주석 등)
    period: str
    unit: str
    before: Decimal | None = None
    after: Decimal | None = None
    decimals_before: int | None = None
    decimals_after: int | None = None
    context_id: str | None = None         # 원본 쪽 context (체커 결과의 근거와 맞춰 보는 열쇠)


def classify_value(old: Decimal, new: Decimal) -> ChangeKind:
    if new == -old:
        return "부호"
    if old != 0 and new != 0:
        ratio = abs(new / old)
        n = ratio.log10()
        if abs(n - n.to_integral_value()) < Decimal("1e-9") and n.to_integral_value() != 0:
            return "단위"
        if abs(new - old) / abs(old) < Decimal("0.01"):
            return "소액"
    return "금액"


def _one(facts: list[Fact]) -> Fact | None:
    """같은 칸에 값이 하나로 정해지면 그 칸, 값이 다른 중복이 있으면 None."""
    return facts[0] if len({(f.value, f.decimals) for f in facts}) == 1 else None


def diff(original: FactSet, corrected: FactSet) -> list[Change]:
    a: dict[tuple, list[Fact]] = {}
    b: dict[tuple, list[Fact]] = {}
    for f in original.facts:
        a.setdefault(cell_key(f), []).append(f)
    for f in corrected.facts:
        b.setdefault(cell_key(f), []).append(f)

    def change(kind, f: Fact, g: Fact | None = None, **kw) -> Change:
        return Change(kind=kind, concept=f.concept, label=f.label, scope=f.scope, body=f.is_statement_body,
                      period=str(f.period), unit=f.unit, context_id=f.context_id, **kw)   # f 는 항상 원본 쪽 칸

    out: list[Change] = []
    for key in a.keys() & b.keys():
        f, g = _one(a[key]), _one(b[key])
        if f is None or g is None:
            if {x.value for x in a[key]} != {x.value for x in b[key]}:
                out.append(change("기타", a[key][0]))
            continue
        if f.value != g.value:
            out.append(change(classify_value(f.value, g.value), f, before=f.value, after=g.value,
                              decimals_before=f.decimals, decimals_after=g.decimals))
        elif f.decimals != g.decimals:
            out.append(change("decimals", f, before=f.value, after=g.value,
                              decimals_before=f.decimals, decimals_after=g.decimals))

    # 삭제·추가 중 '같은 조건·기간·단위·값, 계정만 다름' 짝은 재태깅으로 묶는다
    removed = [f for k in a.keys() - b.keys() for f in a[k][:1]]
    added = [g for k in b.keys() - a.keys() for g in b[k][:1]]
    pool: dict[tuple, list[Fact]] = {}
    for g in added:
        pool.setdefault((g.scope, g.other_dims, g.period, g.unit, g.value), []).append(g)
    used = set()
    for f in removed:
        cands = [g for g in pool.get((f.scope, f.other_dims, f.period, f.unit, f.value), []) if id(g) not in used]
        if cands and f.value != 0:            # 0 은 아무 칸과도 같아 짝이 무의미
            g = cands[0]
            used.add(id(g))
            out.append(change("재태깅", f, new_concept=g.concept, before=f.value, after=g.value))
        else:
            out.append(change("삭제", f, before=f.value, decimals_before=f.decimals))
    for g in added:
        if id(g) not in used:
            out.append(Change(kind="추가", concept=g.concept, label=g.label, scope=g.scope, body=g.is_statement_body,
                              period=str(g.period), unit=g.unit, after=g.value, decimals_after=g.decimals))
    return sorted(out, key=lambda c: (c.kind, c.concept, c.period))
