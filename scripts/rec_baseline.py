"""7-2 기준선 측정 — 유형자산 변동표, AI 없이 (B0 이월만 / B1 이월+검색 1위) + AI 가 낼 수 있는 상한.

    python -m scripts.rec_baseline

- 대상·접수번호·개발/평가 구분은 app/recommender/manifest.json 에 고정 (7-2a). 파일이 없으면 멈춘다.
- 검색 사전은 개발용 5개사로만 만들고 고정 (7-2c).
- 정확도는 네 가지로 (7-2c): 요소 / 유형자산 종류 구성원 / 전체 차원(구성원 조합) / 최종(요소+전체 차원)
- 상한(7-2b): 후보 K개 안에 정답이 있는 비율 = AI 가 후보 중 완벽히 골랐을 때의 최대 정확도
결과: 회사별 표 + 묶음 요약, 데이터셋 output/recommender/cells.jsonl
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from app.recommender.baselines import K_AI, K_SHOW, b0, b1, carry_index, norm
from app.recommender.dataset import Cell, cells_from
from app.recommender.specs import PPE, SPECS, TableSpec
from app.recommender.lexicon import build
from app.recommender.taxonomy import is_standard, load_elements
from app.settings import get_settings
from app.sources import fact_store

MANIFEST = Path("app/recommender/manifest.json")
OUT = Path("output/recommender")
KS = (1, 3, 5, 10)


def locate_pair(rcept: str) -> tuple[Path, Path]:
    raw, facts = get_settings().raw_dir, Path("data/facts")
    zp = next(iter(sorted(raw.rglob(f"*_{rcept}.zip"))), None)
    fp = next(iter(sorted(facts.rglob(f"*_{rcept}.facts.json"))), None)
    if zp is None or fp is None:
        raise SystemExit(f"manifest 의 접수번호 {rcept} 파일이 없습니다 (data/raw·data/facts). 실험 재현 불가 — 먼저 받기·읽기")
    return zp, fp


def load(rcept: str, spec: TableSpec = PPE) -> tuple[Path, list[Cell]]:
    zp, fp = locate_pair(rcept)
    return zp, cells_from(zp, fact_store.load(fp).factset, spec.axis)


def scores(cell: Cell, g, axis: str = PPE.axis) -> dict[str, bool]:
    """채점 네 가지 + 상한(K개 안). 구성원은 열 라벨 조각 순서 = 정답 차원 순서."""
    gold_members = [m for _, m in cell.gold_dims]
    ppe_idx = [a for a, _ in cell.gold_dims].index(axis)
    out = {
        "요소": g.concept == cell.gold_concept,
        "종류 구성원": len(g.dims) > ppe_idx and g.dims[ppe_idx] == gold_members[ppe_idx],
        "전체 차원": list(g.dims) == gold_members,
    }
    out["최종"] = out["요소"] and out["전체 차원"]
    for k in KS:
        c_in = cell.gold_concept in g.concept_ranked[:k]
        m_in = len(g.member_ranked) == len(gold_members) and all(
            m in ranked[:k] for m, ranked in zip(gold_members, g.member_ranked))
        out[f"상한@{k}"] = c_in and m_in
        out[f"요소 상한@{k}"] = c_in
        # 정답이 회사 확장요소·확장구성원이면 후보에 있을 수 없다 → AI 의 정답은 '확장 필요' 판단. 그것까지 맞혔을 때의 상한
        c_ok = c_in or not is_standard(cell.gold_concept)
        m_ok = len(g.member_ranked) == len(gold_members) and all(
            m in ranked[:k] or not is_standard(m) for m, ranked in zip(gold_members, g.member_ranked))
        out[f"확장판단 상한@{k}"] = c_ok and m_ok
    return out


def prior_status(r: dict, prior_cells: list) -> str:
    """전년 상태 (7-2a 와 같은 세 가지) — 유형자산은 manifest 에 고정된 값, 다른 표는 같은 규칙으로 계산."""
    if not r["rcept_2024"]:
        return "전년도 미확보"
    return "전년 이 표 태깅 있음" if prior_cells else "전년 이 표 태깅 없음 (첫 도입)"


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", default="ppe", choices=sorted(SPECS), help="ppe=유형자산(기본) · provisions=충당부채(8-1)")
    spec = SPECS[ap.parse_args(argv).table]
    OUT = spec.out
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    elements = load_elements()

    cur, prior = {}, {}
    for r in manifest["filings"]:                      # 공시 목록·개발/평가 구분은 표와 상관없이 고정 (7-2a)
        if spec is PPE and not r["ppe_cells"]:
            continue
        cur[r["corp_code"]] = load(r["rcept_2025"], spec)
        prior[r["corp_code"]] = load(r["rcept_2024"], spec)[1] if r["rcept_2024"] else []
    rows = [{**r, "prior_status": r["prior_status"] if spec is PPE else prior_status(r, prior[r["corp_code"]])}
            for r in manifest["filings"] if r["corp_code"] in cur and cur[r["corp_code"]][1]]
    dev = [r for r in manifest["filings"] if r["group"] == "개발"]     # 사전은 개발용 5개사 공시 전체 (표가 없어도 라벨은 씀)
    for r in dev:
        if r["corp_code"] not in cur:
            cur[r["corp_code"]] = load(r["rcept_2025"], spec)
    dev_zips = [cur[r["corp_code"]][0] for r in dev] + [locate_pair(r["rcept_2024"])[0] for r in dev if r["rcept_2024"]]
    lex = build(dev_zips, [c for r in dev for c in cur[r["corp_code"]][1]])

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "lexicon_sources.json").write_text(json.dumps({"sources": lex.sources, "concepts": len(lex.concepts),
                                                          "members": len(lex.members)}, ensure_ascii=False), encoding="utf-8")
    # 7-3 AI 입력용: 후보 요소·구성원마다 '여러 회사가 붙인 이름들' (짧은 것부터 6개). 사전과 똑같이 개발용으로만 만든 것
    names = {q: {"names": sorted(n, key=lambda t: (len(t), t))[:6]} for q, n in {**lex.concepts, **lex.members}.items()}
    (OUT / "candidates.json").write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
    per, groups = [], defaultdict(Counter)
    with (OUT / "cells.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            cells = cur[r["corp_code"]][1]
            index = carry_index(prior[r["corp_code"]])
            c = Counter()
            for cell in cells:
                g0, g1 = b0(cell, index), b1(cell, index, lex, elements, spec.context_word)
                s1 = scores(cell, g1, spec.axis)
                carried = g0.source == "이월"
                c["칸"] += 1
                c["B0 최종"] += carried and g0.concept == cell.gold_concept and list(g0.dims) == [m for _, m in cell.gold_dims]
                for k, v in s1.items():
                    c[f"B1 {k}"] += v
                    if not carried:
                        c[f"이월X {k}"] += v
                c["이월X"] += not carried
                c["확장요소"] += not is_standard(cell.gold_concept)
                c["확장구성원"] += any(not is_standard(m) for _, m in cell.gold_dims)
                c["차원 2개 이상"] += len(cell.gold_dims) > 1
                fh.write(json.dumps({**cell.to_json(), "group": r["group"], "prior_status": r["prior_status"],
                                     "source": g1.source, "b1": g1.concept, "b1_dims": list(g1.dims),
                                     "concept_top": g1.concept_ranked[:K_AI],
                                     "member_top": [m[:K_AI] for m in g1.member_ranked]}, ensure_ascii=False) + "\n")
            per.append((r, c))
            groups[r["group"]] += c
            groups[f"{r['group']} · {r['prior_status']}"] += c

    pct = lambda a, b: f"{a / b:4.0%}" if b else "  - "
    print(f"[{spec.name}] 사전: 개발용 {len(dev)}개사 공시 {len(lex.sources)}개 → 요소 {len(lex.concepts)} · 구성원 {len(lex.members)} (고정)")
    print(f"{'묶음':4} {'회사':8} {'전년 상태':16} {'칸':>4} {'B0':>4} | {'B1 요소':>6} {'종류':>4} {'전체차원':>6} {'최종':>4} | "
          f"{'이월X':>4} {'최종':>4} " + " ".join(f"{'상한@' + str(k):>6}" for k in KS))
    for r, c in sorted(per, key=lambda x: (x[0]["group"] != "개발", x[0]["prior_status"], x[0]["corp_name"])):
        print(f"{r['group']:4} {r['corp_name']:8} {r['prior_status'][:14]:16} {c['칸']:4d} {pct(c['B0 최종'], c['칸'])} | "
              f"{pct(c['B1 요소'], c['칸']):>6} {pct(c['B1 종류 구성원'], c['칸'])} {pct(c['B1 전체 차원'], c['칸']):>6} "
              f"{pct(c['B1 최종'], c['칸'])} | {c['이월X']:4d} {pct(c['이월X 최종'], c['이월X'])} "
              + " ".join(f"{pct(c[f'이월X 상한@{k}'], c['이월X']):>6}" for k in KS))
    print()
    for key in sorted(groups):
        c = groups[key]
        n, nx = c["칸"], c["이월X"]
        print(f"[{key}] 칸 {n} · B0 {pct(c['B0 최종'], n)} · B1 최종 {pct(c['B1 최종'], n)} "
              f"(요소 {pct(c['B1 요소'], n)} · 종류 구성원 {pct(c['B1 종류 구성원'], n)} · 전체 차원 {pct(c['B1 전체 차원'], n)})")
        print(f"      이월 안 된 {nx}칸: B1 최종 {pct(c['이월X 최종'], nx)} · AI 상한(요소+전체 차원 K개 안) "
              + " · ".join(f"@{k} {pct(c[f'이월X 상한@{k}'], nx)}" for k in KS)
              + f" · 요소만 상한@{K_AI} {pct(c[f'이월X 요소 상한@{K_AI}'], nx)}"
              + f" · 확장 판단까지 맞히면 상한@{K_AI} {pct(c[f'이월X 확장판단 상한@{K_AI}'], nx)}"
              f" | 차원 2개 이상 {pct(c['차원 2개 이상'], n)} · 정답이 확장요소 {pct(c['확장요소'], n)} · 확장구성원 {pct(c['확장구성원'], n)}")
    print(f"\n* 상한@K = 후보 K개 안에 정답이 다 있는 비율 = AI 가 완벽히 골라도 넘을 수 없는 정확도. AI 후보 {K_AI}개, 화면 추천 {K_SHOW}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
