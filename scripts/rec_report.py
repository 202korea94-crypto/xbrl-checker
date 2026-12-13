"""7-4 평가 한 표 — 이월(코드) + AI 선택 + 추천 태그 검사(코드) + 사람.

    python -m scripts.rec_report            # 평가용 (기본) — AI 를 다시 부르지 않음, 7-3 결과 파일만 읽음
    python -m scripts.rec_report --group 개발

질문 세 가지에 답한다
1) 정확도: 표 전체 칸에서 이월만(B0) / 이월+검색(B1) / 이월+AI
2) 사람 일: 사람이 볼 칸(AI 확신 medium·low, 확장 필요, 검사에 걸림) vs 자동 통과 칸, 자동 통과 중 오답
3) 검사: 확신 high 오답을 R1(중복 태그)·R2(다른 자산)가 잡는가, 정답 태그에 걸리는 헛경보는 몇 개인가
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from app.recommender.review import duplicate_tags, other_asset
from app.recommender.taxonomy import is_standard

OUT = Path("output/recommender")
EXT = "EXTENSION"


def right(pick, gold) -> bool:
    """정답과 같으면 맞음. 정답이 회사 확장이면 'EXTENSION(확장 필요)'도 맞음.
    (첫 버전은 확장 정답에 EXTENSION 만 인정 → 이월이 그 회사의 작년 확장구성원을 그대로 가져온 칸을 오답으로 셌다)"""
    return pick == gold or (not is_standard(gold) and pick == EXT)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", default="평가", choices=["개발", "평가"])
    g = ap.parse_args(argv).group
    ai_path = OUT / f"ai_cells_{g}.jsonl"
    if not ai_path.exists():
        print(f"{ai_path} 가 없습니다 — 먼저 python -m scripts.rec_ai --group {g}")
        return 2
    ai = {}
    for d in map(json.loads, ai_path.read_text(encoding="utf-8").splitlines()):
        ai[(d["company"], d["scope"], d["row_label"], d["col_label"])] = d      # 같은 글자의 칸은 AI 답도 같다 (행 단위 판단)
    cells = [c for c in map(json.loads, (OUT / "cells.jsonl").read_text(encoding="utf-8").splitlines()) if c["group"] == g]

    rows = []
    for c in cells:
        gold_dims = [m for _, m in c["gold_dims"]]
        if c["source"] == "이월":
            concept, dims, conf = c["b1"], c["b1_dims"], "이월"
        else:
            a = ai[(c["company"], c["scope"], c["row_label"], c["col_label"])]
            concept, dims, conf = a["ai_concept"], a["ai_dims"], a["확신"]
        rows.append({**c, "rec_concept": concept, "rec_dims": dims, "conf": conf,
                     "gold_dims_list": gold_dims,
                     "ok": right(concept, c["gold_concept"]) and len(dims) == len(gold_dims)
                     and all(right(p, q) for p, q in zip(dims, gold_dims)),
                     "b0_ok": c["source"] == "이월" and c["b1"] == c["gold_concept"] and c["b1_dims"] == gold_dims,
                     "b1_ok": c["b1"] == c["gold_concept"] and c["b1_dims"] == gold_dims})
    dup = duplicate_tags(rows, "rec_concept", "rec_dims")
    dup_gold = duplicate_tags(rows, "gold_concept", "gold_dims_list")          # 헛경보 기준: 정답 태그에도 걸리나
    for i, r in enumerate(rows):
        r["R1"], r["R2"] = i in dup, other_asset(r["rec_concept"])
        ext = r["rec_concept"] == EXT or EXT in r["rec_dims"]
        r["human"] = r["conf"] in ("medium", "low") or ext or r["R1"] or r["R2"] or r["rec_concept"] is None

    n = len(rows)
    k = Counter()
    for r in rows:
        k["B0"] += r["b0_ok"]; k["B1"] += r["b1_ok"]; k["AI"] += r["ok"]
        k["이월"] += r["conf"] == "이월"
        k["사람"] += r["human"]; k["사람 오답"] += r["human"] and not r["ok"]
        auto = not r["human"]
        k["자동"] += auto; k["자동 오답"] += auto and not r["ok"]
        k["자동 이월"] += auto and r["conf"] == "이월"; k["자동 이월 오답"] += auto and r["conf"] == "이월" and not r["ok"]
        hi_wrong = r["conf"] == "high" and not r["ok"]
        k["high 오답"] += hi_wrong
        k["high 오답 R1"] += hi_wrong and r["R1"]; k["high 오답 R2"] += hi_wrong and r["R2"] and not r["R1"]
        k["high 정답 R1"] += r["conf"] == "high" and r["ok"] and r["R1"]
        k["high 정답 R2"] += r["conf"] == "high" and r["ok"] and r["R2"]

    pct = lambda a, b: f"{a / b:.0%}" if b else "-"
    run = next(iter(sorted((OUT / "ai_runs").glob(f"{g}_*.json"))), None)
    usage = json.loads(run.read_text(encoding="utf-8")).get("usage", {}) if run else {}
    print(f"[{g}] 유형자산 변동표 {n}칸 (이월 {k['이월']} · AI {n - k['이월']})\n")
    print("| 방식 | 최종 정확도 (확장 판단 포함) |\n|---|---|")
    print(f"| B0 이월만 | {pct(k['B0'], n)} |\n| B1 이월 + 검색 1위 | {pct(k['B1'], n)} |\n| **이월 + AI** | **{pct(k['AI'], n)}** |\n")
    print("| 칸 | 수 | 그중 오답 |\n|---|---|---|")
    print(f"| 사람이 볼 칸 (AI medium·low, 확장 필요, 검사 걸림) | {k['사람']} ({pct(k['사람'], n)}) | {k['사람 오답']} |")
    print(f"| 자동 통과 칸 | {k['자동']} ({pct(k['자동'], n)}) | {k['자동 오답']} ({pct(k['자동 오답'], k['자동'])}) |")
    print(f"|  └ 이월 칸 | {k['자동 이월']} | {k['자동 이월 오답']} |")
    print(f"|  └ AI 확신 high | {k['자동'] - k['자동 이월']} | {k['자동 오답'] - k['자동 이월 오답']} |\n")
    print(f"검사가 AI 확신 high 오답 {k['high 오답']}칸 중 잡은 것: R1 중복 태그 {k['high 오답 R1']} · "
          f"R2 다른 자산 {k['high 오답 R2']} (※ R2 는 평가 오답을 본 뒤 만든 규칙)")
    print(f"헛경보 (AI 확신 high 이고 맞았는데 걸림): R1 {k['high 정답 R1']} · R2 {k['high 정답 R2']} · 정답 태그끼리 R1 {len(dup_gold)}칸")
    if usage:
        print(f"비용: 이 묶음 마지막 실행의 새 호출 토큰 입력 {usage.get('input', 0):,} / 출력 {usage.get('output', 0):,} (저장본 재사용분 제외)")
    (OUT / f"report_{g}.json").write_text(json.dumps(dict(k), ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
