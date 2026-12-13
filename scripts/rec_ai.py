"""7-3 AI 선택 단계 실행 + 채점.

    python -m scripts.rec_baseline              # 먼저: 후보(cells.jsonl)·이름표(candidates.json) 만들기 — AI 없음
    python -m scripts.rec_ai                    # 개발용 회사로 (지침서 다듬기용, 몇 번이든)
    python -m scripts.rec_ai --group 평가        # 평가용 — 한 번만. 이미 돌렸으면 멈춘다 (결과 보고 지침서를 고치면 반칙)

- 이월된 칸은 이월 결과 그대로 (AI 안 부름). 이월 안 된 칸만 표 단위로 AI 에 보낸다
- 표마다 N_SAMPLES(3)번 묻고 다수결 — 답이 갈린 판단은 확신을 medium 이하로 (사람 확인)
- 응답은 output/recommender/ai_cache/ 에 저장 → 같은 모델·지침서·입력이면 다시 부르지 않음 (비용 0, 재현 가능)
- 채점(확장 판단 포함): 정답이 표준 요소·구성원이면 그걸 골라야, 회사 확장이면 EXTENSION 이라고 해야 맞음
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from app.recommender.chooser import EXTENSION, N_SAMPLES, ask, build_tables, validate, vote
from app.recommender.taxonomy import is_standard
from app.recommender.specs import SPECS
from app.settings import get_settings

OUT = Path("output/recommender")
RANK = {"high": 0, "medium": 1, "low": 2}


def ok(pick: str | None, gold: str) -> bool:
    return pick == gold if is_standard(gold) else pick == EXTENSION


def grade(cell: dict, row_pick, part_picks) -> dict:
    gold_members = [m for _, m in cell["gold_dims"]]
    concept_ok = ok(row_pick.qname, cell["gold_concept"])
    dims_ok = len(part_picks) == len(gold_members) and all(ok(p.qname, g) for p, g in zip(part_picks, gold_members))
    b1_ok = (is_standard(cell["gold_concept"]) and cell["b1"] == cell["gold_concept"]
             and cell["b1_dims"] == gold_members and all(is_standard(m) for m in gold_members))
    conf = max([row_pick, *part_picks], key=lambda p: RANK[p.confidence]).confidence     # 가장 약한 확신
    ext = row_pick.qname == EXTENSION or any(p.qname == EXTENSION for p in part_picks)
    invalid = row_pick.qname is None or any(p.qname is None for p in part_picks)
    return {"요소": concept_ok, "전체 차원": dims_ok, "최종": concept_ok and dims_ok, "B1": b1_ok,
            "확신": conf, "확장 표시": ext, "검증 실패": invalid}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", default="개발", choices=["개발", "평가"])
    ap.add_argument("--again", action="store_true", help="평가용을 다시 돌림 (기록에 '재실행'으로 남음)")
    ap.add_argument("--table", default="ppe", choices=sorted(SPECS), help="ppe=유형자산(기본) · provisions=충당부채(8-1)")
    args = ap.parse_args(argv)
    spec = SPECS[args.table]
    OUT = spec.out
    PROMPT_VERSION = spec.prompt_version

    s = get_settings()
    if not s.has_openai_key():
        print("OpenAI 키가 없습니다 — .env 에 OPENAI_API_KEY=... 를 넣으세요 (키를 채팅·코드에 쓰지 마세요)")
        return 2
    cells_path = OUT / "cells.jsonl"
    if not cells_path.exists():
        print("output/recommender/cells.jsonl 이 없습니다 — 먼저 python -m scripts.rec_baseline")
        return 2
    run_file = OUT / "ai_runs" / f"{args.group}_{PROMPT_VERSION}_{s.openai_model}.json"
    if args.group == "평가" and run_file.exists() and not args.again:
        print(f"평가용은 이미 한 번 돌렸습니다 ({run_file}). 결과를 보고 지침서를 고쳐 다시 재면 평가가 아니게 됩니다.\n"
              "꼭 다시 돌려야 하면 --again (기록에 재실행으로 남음)")
        return 3

    from openai import OpenAI       # 여기서 import → 키·패키지 없이도 나머지 코드·테스트는 돈다
    client = OpenAI(api_key=s.openai_api_key.get_secret_value(), timeout=180, max_retries=2)
    info = json.loads((OUT / "candidates.json").read_text(encoding="utf-8"))
    cells = [c for c in map(json.loads, cells_path.read_text(encoding="utf-8").splitlines())
             if c["group"] == args.group and c["source"] == "검색"]
    tables = build_tables(cells, info, spec.name)

    usage, problems, picks_by_table = Counter(), [], {}
    for i, t in enumerate(tables, 1):
        recs = [ask(client, s.openai_model, t, OUT / "ai_cache", k, spec.system_prompt, spec.prompt_version)
                for k in range(N_SAMPLES)]
        ok_raws = [r["raw"] for r in recs if not r.get("error") and r.get("raw")]
        for r in recs:
            if r.get("error"):
                problems.append(f"{t.payload['table']['company']} {t.key[1]}: {r['error']}")
            if not r.get("cached"):
                usage.update(r.get("usage") or {})
        merged = vote(ok_raws) if ok_raws else {}            # 전부 실패하면 빈 답 → 검증에서 모든 칸이 사람 확인
        picks, probs = validate(merged, t)
        picks_by_table[t.key] = picks
        problems += [f"{t.payload['table']['company']} {t.key[1]}: {p}" for p in probs]
        split = sum(x["agree"] != f"{len(ok_raws)}/{len(ok_raws)}" for k in ("rows", "parts") for x in merged.get(k, []))
        tag = "저장본" if all(r.get("cached") for r in recs) else "호출"
        print(f"  [{i}/{len(tables)}] {t.payload['table']['company']} {t.key[1]} 행 {len(t.row_id)} · 열 조각 {len(t.part_id)}"
              f" · {len(ok_raws)}번 중 답이 갈린 판단 {split}개 ({tag})")

    groups, detail = defaultdict(Counter), []
    for c in cells:
        t = next(t for t in tables if t.key == (c["rcept_no"], c["scope"]))
        picks = picks_by_table[t.key]
        row = picks[t.row_id[c["row_label"]]]
        parts = [picks[t.part_id[p]] for p in c["col_label"].split(" / ")]
        g = grade(c, row, parts)
        detail.append({**{k: c[k] for k in ("company", "scope", "row_label", "col_label", "gold_concept", "gold_dims")},
                       "ai_concept": row.qname, "ai_dims": [p.qname for p in parts], "reason": row.reason, **g})
        for key in (args.group, f"{args.group} · {c['prior_status']}"):
            k = groups[key]
            k["칸"] += 1
            for m in ("요소", "전체 차원", "최종", "B1", "확장 표시", "검증 실패"):
                k[m] += g[m]
            k[f"확신 {g['확신']}"] += 1
            k[f"확신 {g['확신']} 오답"] += not g["최종"]

    pct = lambda a, b: f"{a / b:4.0%}" if b else "  - "
    print(f"\n[{spec.name}] 모델 {s.openai_model} · 지침서 {PROMPT_VERSION} · 표 {len(tables)}개 · 이번 실행 토큰 입력 {usage['input']:,} / 출력 {usage['output']:,}")
    for key in sorted(groups):
        k = groups[key]
        n = k["칸"]
        print(f"[{key}] 이월 안 된 {n}칸: AI 최종 {pct(k['최종'], n)} (요소 {pct(k['요소'], n)} · 전체 차원 {pct(k['전체 차원'], n)})"
              f" vs B1 {pct(k['B1'], n)} | 확신 high {k['확신 high']}칸 중 오답 {pct(k['확신 high 오답'], k['확신 high'])}"
              f" · medium {k['확신 medium']} · low {k['확신 low']} · 확장 표시 {k['확장 표시']} · 검증 실패 {k['검증 실패']}")
    if problems:
        print(f"\nAI 출력 검증 문제 {len(problems)}건 (해당 칸은 사람 확인):")
        for p in problems[:15]:
            print("  -", p)
    run_file.parent.mkdir(parents=True, exist_ok=True)
    run_file.write_text(json.dumps({"model": s.openai_model, "prompt_version": PROMPT_VERSION, "group": args.group,
                                    "again": args.again, "usage": dict(usage), "summary": {k: dict(v) for k, v in groups.items()},
                                    "problems": problems}, ensure_ascii=False, indent=1), encoding="utf-8")
    with (OUT / f"ai_cells_{args.group}.jsonl").open("w", encoding="utf-8") as fh:
        for d in detail:
            fh.write(json.dumps(d, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
