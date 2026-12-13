"""7-4 추천 태그 검사 — AI 가 고른 태그를 코드가 다시 본다 (AI 몫이 아니라 규칙).

R1 중복 태그 : 같은 표의 서로 다른 칸이 같은 (요소, 차원, 기간)을 받음.
              XBRL 에서 사실 하나는 태그 하나 — 두 칸이 같은 태그면 적어도 하나는 틀렸다 (금액이 같아도 '두 행이 같은 것'은 의심).
              → 원리에서 나온 규칙이라 평가용 오답을 보기 전에도 만들 수 있었음
R2 다른 자산 : 유형자산 표인데 다른 자산(무형자산·투자부동산·사용권자산·영업권·생물자산)의 요소.
              ※ 평가용 오답('사업결합'에 무형자산 요소)을 **본 뒤에** 만든 규칙 → 이 규칙의 적중률은 낙관적. 따로 표시한다
EXTENSION('확장 필요')은 아직 태그가 없으니 검사 대상이 아니다 (이미 사람 확인 칸).
"""

from __future__ import annotations

from collections import defaultdict

EXTENSION = "EXTENSION"
OTHER_ASSETS = ("IntangibleAssets", "InvestmentProperty", "RightofuseAssets", "Goodwill", "BiologicalAssets")


def tag_of(concept: str | None, dims: list[str | None], period: str) -> tuple | None:
    if not concept or concept == EXTENSION or any(d in (None, EXTENSION) for d in dims):
        return None
    return (concept, tuple(dims), period)


def duplicate_tags(cells: list[dict], concept_key: str, dims_key: str) -> set[int]:
    """같은 (공시, 연결/별도) 안에서 태그가 겹치는 칸 번호들."""
    seen: dict[tuple, list[int]] = defaultdict(list)
    for i, c in enumerate(cells):
        t = tag_of(c[concept_key], c[dims_key], c["period"])
        if t is not None:
            seen[(c["rcept_no"], c["scope"], t)].append(i)
    return {i for idx in seen.values() if len(idx) > 1 for i in idx}


def other_asset(concept: str | None) -> bool:
    if not concept or concept == EXTENSION:
        return False
    name = concept.split(":")[-1]
    return "PropertyPlantAndEquipment" not in name and any(w in name for w in OTHER_ASSETS)
