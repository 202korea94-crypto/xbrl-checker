"""7-2 기준선 측정 — 유형자산 변동표, AI 없이 (B0 이월만 / B1 이월+검색 1위).

    python -m scripts.rec_baseline            # 개발용·평가용 회사 모두 (평가용은 보기만, 조정은 개발용에서만)

결과: 회사별 표 + 묶음 요약, 데이터셋은 output/recommender/cells.jsonl (사람이 보는 입력 + 정답)
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from app.recommender.baselines import b0, b1, carry_index, norm
from app.recommender.dataset import PPE_AXIS, cells_from, standard_labels
from app.recommender.taxonomy import is_standard, load_elements
from app.settings import get_settings
from app.sources import fact_store

# 개발용 5개사 — 결과를 보기 전에 정함 (이월 가능 3 + 첫 도입 2). 나머지는 평가용.
DEV = {"00126380", "00106119", "00129989", "00121570", "00186717"}   # 삼성전자·금양·코스모신소재·문배철강·태양
OUT = Path("output/recommender")


def filings() -> dict[tuple[str, int], tuple[Path, Path]]:
    """(회사코드, 연도) → (원본 zip, 숫자 파일). 같은 연도 여러 버전이면 마지막 접수(정정 반영)."""
    raw, facts = get_settings().raw_dir, Path("data/facts")
    out = {}
    for fp in sorted(facts.rglob("*.facts.json")):
        code, year, rcept = fp.name.split(".")[0].split("_")
        zp = next(iter(sorted(raw.rglob(f"*_{rcept}.zip"))), None)
        if zp is None:
            continue
        key = (code, int(year))
        if key not in out or rcept > out[key][0].stem.split("_")[2]:
            out[key] = (zp, fp)
    return out


def main() -> int:
    elements = load_elements()
    files = filings()
    companies = sorted({c for c, y in files if y == 2025})
    data, std_by_company, cells_by = {}, {}, {}
    for code in companies:
        zp, fp = files[(code, 2025)]
        fs = fact_store.load(fp).factset
        cells_by[code] = cells_from(zp, fs)
        std_by_company[code] = standard_labels(zp)
        prior = files.get((code, 2024))
        data[code] = []
        if prior:
            pfs = fact_store.load(prior[1]).factset
            data[code] = cells_from(prior[0], pfs)
    companies = [c for c in companies if cells_by[c]]

    OUT.mkdir(parents=True, exist_ok=True)
    rows, total = [], defaultdict(Counter)
    with (OUT / "cells.jsonl").open("w", encoding="utf-8") as fh:
        for code in companies:
            # 라벨 사전은 '다른 회사들' 공시에서만 — 이 회사 자신의 라벨로 답을 찾으면 안 됨
            labels, member_labels = {}, {}
            for other, std in std_by_company.items():
                if other == code:
                    continue
                for q, lab in std.items():
                    if is_standard(q):
                        labels.setdefault(q, lab)
                for c in cells_by.get(other, []):
                    m = c.gold_member
                    if m and is_standard(m):
                        member_labels.setdefault(m, std.get(m, m).replace(" [구성요소]", ""))
            index = carry_index(data[code])
            group = "개발" if code in DEV else "평가"
            first_year = not data[code]
            c = Counter()
            for cell in cells_by[code]:
                g0, g1 = b0(cell, index), b1(cell, index, labels, member_labels, elements)
                gm, gc = cell.gold_member, cell.gold_concept
                c["칸"] += 1
                c["정답 확장요소"] += not is_standard(gc)
                c["정답 확장구성원"] += bool(gm) and not is_standard(gm)
                c["라벨사전에 정답"] += gc in labels
                c["쉬운 칸"] += gc in labels and norm(labels[gc]) == norm(cell.row_label)
                c["B0 제안"] += g0.source == "이월"
                c["B0 요소"] += g0.concept == gc
                c["B0 둘다"] += g0.concept == gc and g0.member == gm
                c["B1 요소"] += g1.concept == gc
                c["B1 구성원"] += g1.member == gm
                c["B1 둘다"] += g1.concept == gc and g1.member == gm
                c["B1 요소 상위3"] += gc in g1.top3_concepts
                nc = g0.source != "이월"
                c["이월 안 됨"] += nc
                c["이월 안 됨 B1 요소"] += nc and g1.concept == gc
                c["이월 안 됨 B1 둘다"] += nc and g1.concept == gc and g1.member == gm
                c["이월 안 됨 B1 요소 상위3"] += nc and gc in g1.top3_concepts
                fh.write(json.dumps({**cell.to_json(), "group": group, "first_year": first_year,
                                     "b0": g0.concept, "b1": g1.concept, "b1_member": g1.member,
                                     "b1_top3": g1.top3_concepts}, ensure_ascii=False) + "\n")
            name = cells_by[code][0].company
            rows.append((group, name, first_year, c))
            total[group] += c
            total[f"{group}·{'첫 도입' if first_year else '이월 가능'}"] += c

    pct = lambda a, b: f"{a / b:5.0%}" if b else "   - "
    print(f"{'묶음':4} {'회사':10} {'구분':6} {'칸':>4} {'B0 둘다':>7} {'B1 둘다':>7} {'B1 요소':>7} {'이월X칸':>6} {'이월X B1':>8} {'상위3':>6} {'쉬운칸':>6} {'확장':>5}")
    for group, name, fy, c in sorted(rows, key=lambda r: (r[0] != "개발", r[2], r[1])):
        print(f"{group:4} {name:10} {'첫 도입' if fy else '이월 가능':6} {c['칸']:4d} {pct(c['B0 둘다'], c['칸']):>7} "
              f"{pct(c['B1 둘다'], c['칸']):>7} {pct(c['B1 요소'], c['칸']):>7} {c['이월 안 됨']:6d} "
              f"{pct(c['이월 안 됨 B1 둘다'], c['이월 안 됨']):>8} {pct(c['이월 안 됨 B1 요소 상위3'], c['이월 안 됨']):>6} "
              f"{pct(c['쉬운 칸'], c['칸']):>6} {pct(c['정답 확장요소'] + c['정답 확장구성원'], c['칸']):>5}")
    print()
    for key in sorted(total):
        c = total[key]
        print(f"[{key}] 칸 {c['칸']} · B0 둘다 {pct(c['B0 둘다'], c['칸'])} · B1 둘다 {pct(c['B1 둘다'], c['칸'])}"
              f" (요소 {pct(c['B1 요소'], c['칸'])}, 구성원 {pct(c['B1 구성원'], c['칸'])})"
              f" · 이월 안 된 {c['이월 안 됨']}칸에서 B1 둘다 {pct(c['이월 안 됨 B1 둘다'], c['이월 안 됨'])}"
              f" / 요소 상위3 {pct(c['이월 안 됨 B1 요소 상위3'], c['이월 안 됨'])}"
              f" · 정답이 라벨사전에 있음 {pct(c['라벨사전에 정답'], c['칸'])} · 쉬운 칸 {pct(c['쉬운 칸'], c['칸'])}"
              f" · 정답이 확장요소 {pct(c['정답 확장요소'], c['칸'])}·확장구성원 {pct(c['정답 확장구성원'], c['칸'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
