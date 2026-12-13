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
from app.recommender.specs import SPECS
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
    ap.add_argument("--table", default="ppe", choices=sorted(SPECS))
    args = ap.parse_args(argv)
    g, spec = args.group, SPECS[args.table]
    OUT = spec.out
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
                     "exact": concept == c["gold_concept"] and list(dims) == gold_dims,     # 제출된 태그와 완전히 같음
                     "b0_ok": c["source"] == "이월" and c["b1"] == c["gold_concept"] and c["b1_dims"] == gold_dims,
                     "b1_ok": c["b1"] == c["gold_concept"] and c["b1_dims"] == gold_dims})
    dup = duplicate_tags(rows, "rec_concept", "rec_dims")
    dup_gold = duplicate_tags(rows, "gold_concept", "gold_dims_list")          # 헛경보 기준: 정답 태그에도 걸리나
    for i, r in enumerate(rows):
        r["R1"], r["R2"] = i in dup, spec.other_asset_check and other_asset(r["rec_concept"])
        ext = r["rec_concept"] == EXT or EXT in r["rec_dims"]
        r["human"] = (r["conf"] in ("medium", "low") or ext or r["R1"] or r["R2"] or r["rec_concept"] is None
                      or (r["conf"] == "high" and not spec.trust_high))      # 확신을 믿지 않는 표 → AI 칸은 전부 사람

    n = len(rows)
    k = Counter()
    for r in rows:
        k["B0"] += r["b0_ok"]; k["B1"] += r["b1_ok"]; k["AI"] += r["ok"]; k["AI 정확"] += r["exact"]
        if r["conf"] != "이월":
            k["AI칸"] += 1; k["AI칸 정확"] += r["exact"]; k["AI칸 확장포함"] += r["ok"]; k["AI칸 B1"] += r["b1_ok"]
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
    # 이 지침서 버전의 실행 기록 중 가장 최근 것 (이름순 첫 파일을 읽으면 옛 버전 v1 의 비용이 나왔다 — 검토 에이전트가 찾음, E24)
    runs = sorted((OUT / "ai_runs").glob(f"{g}_{spec.prompt_version}_*.json"), key=lambda p: p.stat().st_mtime)
    run = runs[-1] if runs else None
    usage = json.loads(run.read_text(encoding="utf-8")).get("usage", {}) if run else {}
    print(f"[{g}] {spec.name} {n}칸 · AI 확신 high 자동 통과: {'예' if spec.trust_high else '아니오 (개발용에서 확신이 검증되지 않음)'} ·  (이월 {k['이월']} · AI {n - k['이월']})\n")
    p1 = lambda a, b: f"{a / b:.1%}" if b else "-"
    print("정확도 두 가지 — ① 정확 일치: 요소·구성원이 회사가 제출한 태그와 완전히 같음 /"
          " ② 확장 판단 포함: 정답이 회사 확장요소·확장구성원인 칸은 '확장 필요'라고 하면 맞음 (어떤 확장을 만들지는 사람 몫)")
    print("| 방식 | ① 정확 일치 | ② 확장 판단 포함 |\n|---|---|---|")
    print(f"| B0 이월만 | {p1(k['B0'], n)} | {p1(k['B0'], n)} |\n| B1 이월 + 검색 1위 | {p1(k['B1'], n)} | {p1(k['B1'], n)} |"
          f"\n| **이월 + AI** | **{p1(k['AI 정확'], n)}** | **{p1(k['AI'], n)}** |")
    print(f"(B0·B1 은 '확장 필요'라고 말하지 못하므로 ①=②)  AI 가 판단한 {k['AI칸']}칸만: ① {p1(k['AI칸 정확'], k['AI칸'])}"
          f" · ② {p1(k['AI칸 확장포함'], k['AI칸'])} · B1 {p1(k['AI칸 B1'], k['AI칸'])}\n")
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
