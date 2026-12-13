"""7-2 기준선 — AI 없이 어디까지 되나.

B0 이월만     : 전년도 같은 회사 표에서 같은 (연결/별도, 행 라벨, 열 라벨) 칸의 태그를 그대로. 없으면 '제안 없음'.
B1 이월+검색  : B0 이 없는 칸만, 라벨 글자 비슷한 순으로 택소노미 후보를 뽑아 1위를 그대로.

검색은 일부러 단순하게 (글자 두 개씩 겹치는 정도 + 기간 유형 + 표 맥락). AI 가 더한 몫을 재려면 기준선이 투명해야 한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.recommender.dataset import Cell
from app.recommender.taxonomy import Element, is_standard, type_fits

# 검색 점수의 '표 맥락' 가산 — 유형자산 변동표 안의 칸이므로 이름에 유형자산이 들어간 요소를 조금 앞으로.
# 개발용 회사에서만 정한 값 (평가용 회사를 보고 고치지 않는다).
CONTEXT_BONUS = 0.45      # 개발용 5개사에서 0.15·0.3·0.45·0.6 비교 → 0.45부터 같음, 가장 작은 값
CONTEXT_WORD = "PropertyPlantAndEquipment"


def norm(text: str) -> str:
    return re.sub(r"[\s,·()\[\]{}'\"./-]", "", text or "")


def bigrams(text: str) -> set[str]:
    t = norm(text)
    return {t[i:i + 2] for i in range(len(t) - 1)} or {t}


def dice(a: str, b: str) -> float:
    x, y = bigrams(a), bigrams(b)
    return 2 * len(x & y) / (len(x) + len(y)) if x and y else 0.0


@dataclass
class Guess:
    concept: str | None
    member: str | None
    source: str                     # 이월 / 검색 / 없음
    top3_concepts: list[str]
    top3_members: list[str]


def carry_index(prior: list[Cell]) -> dict[tuple[str, str, str], Cell]:
    return {(c.scope, norm(c.row_label), norm(c.col_label)): c for c in prior}


def b0(cell: Cell, index: dict) -> Guess:
    hit = index.get((cell.scope, norm(cell.row_label), norm(cell.col_label)))
    if hit is None:
        return Guess(None, None, "없음", [], [])
    return Guess(hit.gold_concept, hit.gold_member, "이월", [hit.gold_concept], [hit.gold_member])


def search_concepts(cell: Cell, labels: dict[str, str], elements: dict[str, Element], k: int = 3) -> list[str]:
    scored = []
    for q, lab in labels.items():
        el = elements.get(q)
        if (el is None or el.abstract or el.is_member or el.period_type != cell.period_kind or not is_standard(q)
                or not type_fits(el.item_type, cell.unit)):
            continue
        s = dice(cell.row_label, lab) + (CONTEXT_BONUS if CONTEXT_WORD in q else 0)
        scored.append((s, q))
    return [q for _, q in sorted(scored, reverse=True)[:k]]


def search_members(cell: Cell, member_labels: dict[str, str], k: int = 3) -> list[str]:
    # 열 라벨이 여러 조각(예: '감가상각누계액 / 기계장치')이면 조각마다 비교해 가장 비슷한 것 — 정답 구조는 보지 않는다
    parts = cell.col_label.split(" / ")
    scored = sorted(((max(dice(p, lab) for p in parts), q) for q, lab in member_labels.items()), reverse=True)
    return [q for _, q in scored[:k]]


def b1(cell: Cell, index: dict, labels: dict, member_labels: dict, elements: dict) -> Guess:
    g = b0(cell, index)
    if g.source == "이월":
        return g
    cs, ms = search_concepts(cell, labels, elements), search_members(cell, member_labels)
    return Guess(cs[0] if cs else None, ms[0] if ms else None, "검색", cs, ms)
