"""7-2c 고정 검색 사전 — 개발용 회사들의 공시에서만 만든다.

넣는 것:
- 라벨 파일의 모든 라벨 역할(표준·간략·기초·기말·합계·음수 …) — 회사가 표에 실제로 찍는 이름이 여기 있다
- 개발용 회사 표의 (행 글자 → 정답 요소), (열 글자 조각 → 정답 구성원) — 사람이 붙인 실제 대응
빼는 것: 회사 확장요소(남의 회사 것을 추천하면 안 됨), 평가용 회사의 어떤 것도
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from app.recommender.baselines import Lexicon
from app.recommender.dataset import Cell, clean, labels_by_role


def build(dev_zips: list[Path], dev_cells: list[Cell]) -> Lexicon:
    lex = Lexicon(sources=sorted(p.name for p in dev_zips))
    for zp in dev_zips:
        with zipfile.ZipFile(zp) as z:
            for q, roles in labels_by_role(z).items():
                for text in roles.values():
                    if q.endswith("Member"):
                        lex.add_member(q, clean(text))
                    else:
                        lex.add_concept(q, text)
    for c in dev_cells:
        lex.add_concept(c.gold_concept, c.row_label)
        for part, (_, m) in zip(c.col_label.split(" / "), c.gold_dims):
            lex.add_member(m, part)
    return lex
