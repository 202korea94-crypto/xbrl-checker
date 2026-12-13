"""7-2 기준선 — AI 없이 어디까지 되나.

B0 이월만     : 전년도 같은 회사 표에서 같은 (연결/별도, 행 라벨, 열 라벨) 칸의 태그를 그대로. 없으면 '제안 없음'.
B1 이월+검색  : B0 이 없는 칸만, 라벨 사전에서 글자가 비슷한 순으로 후보를 뽑아 1위를 그대로.

7-2b 에서 검색을 고침 (사용자 검토: 후보 3개 안에 정답이 없어 AI 가 완벽해도 +2.6%p 가 한계였음)
- 라벨 사전 = 요소마다 '여러 이름'(별칭): 표준 라벨 + 회사들이 실제로 표에 찍은 라벨(간략·기초·기말 라벨)
  예) AdditionsOtherThanThroughBusinessCombinationsPropertyPlantAndEquipment ← '취득', '일반취득 및 자본적지출' …
- 사전은 **개발용 5개사**의 공시에서만 만들고 고정한다 (7-2c: 사전이 바뀌면 정확도가 10%p 넘게 흔들림 → AI 기여를 재려면 고정)
- AI 에게 줄 후보 수(K_AI)와 사람에게 보여 줄 추천 수(K_SHOW)를 나눈다
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.recommender.dataset import Cell
from app.recommender.taxonomy import Element, is_standard, type_fits

CONTEXT_BONUS = 0.45      # 개발용 5개사에서 0.15·0.3·0.45·0.6 비교 → 0.45부터 같음, 가장 작은 값 (7-2)
CONTEXT_WORD = "PropertyPlantAndEquipment"
K_AI, K_SHOW = 10, 3      # AI 가 고를 후보 수 / 화면에 보여 줄 추천 수 (7-2b: 상한 측정으로 정함)


def norm(text: str) -> str:
    return re.sub(r"[\s,·()\[\]{}'\"./-]", "", text or "")


def bigrams(text: str) -> set[str]:
    t = norm(text)
    return {t[i:i + 2] for i in range(len(t) - 1)} or {t}


def dice(a: str, b: str) -> float:
    x, y = bigrams(a), bigrams(b)
    return 2 * len(x & y) / (len(x) + len(y)) if x and y else 0.0


@dataclass
class Lexicon:
    """고정된 검색 사전. concepts·members: qname → 별칭들."""
    concepts: dict[str, set[str]] = field(default_factory=dict)
    members: dict[str, set[str]] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)      # 어느 공시로 만들었나 (재현용)

    def add_concept(self, q: str, label: str) -> None:
        if is_standard(q) and label:
            self.concepts.setdefault(q, set()).add(label)

    def add_member(self, q: str, label: str) -> None:
        if is_standard(q) and label:
            self.members.setdefault(q, set()).add(label)


@dataclass
class Guess:
    concept: str | None
    dims: tuple[str, ...]                 # 열 라벨 조각마다 고른 구성원 (조각 순서)
    source: str                           # 이월 / 검색 / 없음
    concept_ranked: list[str] = field(default_factory=list)          # 상위 K_AI
    member_ranked: list[list[str]] = field(default_factory=list)     # 조각마다 상위 K_AI


def carry_index(prior: list[Cell]) -> dict[tuple[str, str, str], Cell]:
    return {(c.scope, norm(c.row_label), norm(c.col_label)): c for c in prior}


def b0(cell: Cell, index: dict) -> Guess:
    hit = index.get((cell.scope, norm(cell.row_label), norm(cell.col_label)))
    if hit is None:
        return Guess(None, (), "없음")
    members = tuple(m for _, m in hit.gold_dims)
    return Guess(hit.gold_concept, members, "이월", [hit.gold_concept], [[m] for m in members])


def rank_concepts(cell: Cell, lex: Lexicon, elements: dict[str, Element], k: int = K_AI,
                  context_word: str = CONTEXT_WORD) -> list[str]:
    scored = []
    for q, names in lex.concepts.items():
        el = elements.get(q)
        if (el is None or el.abstract or el.is_member or el.period_type != cell.period_kind
                or not type_fits(el.item_type, cell.unit)):
            continue
        s = max(dice(cell.row_label, n) for n in names) + (CONTEXT_BONUS if context_word in q else 0)
        scored.append((s, q))
    return [q for _, q in sorted(scored, reverse=True)[:k]]


def rank_members(part: str, lex: Lexicon, k: int = K_AI) -> list[str]:
    scored = sorted(((max(dice(part, n) for n in names), q) for q, names in lex.members.items()), reverse=True)
    return [q for _, q in scored[:k]]


def b1(cell: Cell, index: dict, lex: Lexicon, elements: dict, context_word: str = CONTEXT_WORD) -> Guess:
    g = b0(cell, index)
    if g.source == "이월":
        return g
    cs = rank_concepts(cell, lex, elements, context_word=context_word)
    ms = [rank_members(p, lex) for p in cell.col_label.split(" / ")]
    return Guess(cs[0] if cs else None, tuple(m[0] if m else "" for m in ms), "검색", cs, ms)
