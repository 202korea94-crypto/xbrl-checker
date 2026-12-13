"""7-5 승인 화면용 '판단 목록' — 화면 없이 만들고 테스트할 수 있게 화면 코드와 나눈다.

사람이 승인하는 단위 = 칸이 아니라 **판단**
  - 행 판단: 행 라벨 → 요소 하나 (같은 표에서 같은 행이면 요소가 같다, 7-3)
  - 열 판단: 열 조각 → 구성원 하나
  SK하이닉스 연결 표처럼 칸이 수백 개여도 판단은 25개 정도 → 사람은 25번만 본다.

판단마다 누가 냈나(이월 / AI), 추천 1개 + 다른 후보 2개(K_SHOW=3), 확신·3번 중 일치, 코드 검사 결과를 붙이고
'사람이 볼 것'인지 정한다. AI 는 부르지 않는다 — 7-3 에서 저장한 응답(ai_cache)만 읽는다.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from app.recommender.baselines import K_SHOW
from app.recommender.chooser import EXTENSION, N_SAMPLES, build_tables, cache_key, validate, vote
from app.recommender.review import duplicate_tags, other_asset
from app.recommender.specs import PPE, TableSpec

OUT = Path("output/recommender")


@dataclass
class Decision:
    kind: str                      # 행 / 열
    label: str                     # 표에 찍힌 행 이름 또는 열 조각
    source: str                    # 이월 / AI / 이월+AI
    recommended: str | None        # qname · EXTENSION · None(AI 답 검증 실패)
    options: list[str]             # 화면에 보여 줄 선택지: 추천 + 다른 후보 (최대 K_SHOW) + 확장 필요
    confidence: str = ""           # high / medium / low / 이월
    agree: str = ""                # '3/3' 같은 3번 중 일치
    reason: str = ""
    checks: list[str] = field(default_factory=list)      # 코드 검사에 걸린 이유
    cells: int = 0                 # 이 판단이 정하는 칸 수
    gold: str | None = None        # 회사가 실제 제출한 태그 (데모·채점용. 화면에서는 기본으로 숨김)
    more: list[str] = field(default_factory=list)        # 화면 3개 밖의 나머지 AI 후보 (사람이 직접 고를 수 있게)
    trust_high: bool = True        # 이 표 종류에서 AI 확신 high 를 믿나 (specs.TableSpec.trust_high)

    @property
    def needs_human(self) -> bool:
        return (self.recommended in (None, EXTENSION) or self.confidence in ("medium", "low")
                or bool(self.checks) or (self.source != "이월" and not self.trust_high))


@dataclass
class TableView:
    rcept_no: str
    scope: str
    company: str
    prior_status: str
    cells: list[dict]
    rows: list[Decision]
    parts: list[Decision]

    @property
    def decisions(self) -> list[Decision]:
        return self.rows + self.parts


def _options(rec: str | None, ranked: list[str]) -> list[str]:
    opts = [q for q in [rec, *ranked] if q and q != EXTENSION]
    opts = list(dict.fromkeys(opts))[:K_SHOW]
    return opts + [EXTENSION]


def _ai_picks(t, model: str, cache_dir: Path, spec: TableSpec = PPE) -> tuple[dict, dict]:
    raws = []
    for k in range(N_SAMPLES):
        p = cache_dir / f"{cache_key(model, t.payload, k, spec.system_prompt, spec.prompt_version)}.json"
        if p.exists():
            rec = json.loads(p.read_text(encoding="utf-8"))
            if rec.get("raw"):
                raws.append(rec["raw"])
    merged = vote(raws) if raws else {}
    picks, _ = validate(merged, t)
    agree = {x["id"]: x.get("agree", "") for k in ("rows", "parts") for x in merged.get(k, [])}
    return picks, agree


def build(group: str, model: str, out: Path | None = None, spec: TableSpec = PPE) -> list[TableView]:
    out = out or spec.out
    info = json.loads((out / "candidates.json").read_text(encoding="utf-8"))
    cells = [c for c in map(json.loads, (out / "cells.jsonl").read_text(encoding="utf-8").splitlines()) if c["group"] == group]
    ai_tables = {t.key: t for t in build_tables([c for c in cells if c["source"] == "검색"], info, spec.name)}

    by_table = defaultdict(list)
    for c in cells:
        by_table[(c["rcept_no"], c["scope"])].append(c)

    views = []
    for key, tcells in by_table.items():
        t = ai_tables.get(key)
        picks, agree = _ai_picks(t, model, out / "ai_cache", spec) if t else ({}, {})
        rows, parts = {}, {}
        # 1) AI 판단 — 표 단위 응답에서
        if t:
            for label, rid in t.row_id.items():
                p = picks[rid]
                rows[label] = Decision("행", label, "AI", p.qname, _options(p.qname, t.row_cands[rid]),
                                       p.confidence, agree.get(rid, ""), p.reason)
                rows[label].more = [q for q in t.row_cands[rid] if q not in rows[label].options]
            for label, pid in t.part_id.items():
                p = picks[pid]
                parts[label] = Decision("열", label, "AI", p.qname, _options(p.qname, t.part_cands[pid]),
                                        p.confidence, agree.get(pid, ""), p.reason)
                parts[label].more = [q for q in t.part_cands[pid] if q not in parts[label].options]
        # 2) 이월 판단 — 전년 태그. AI 판단과 같은 행·조각이면 충돌을 숨기지 않고 표시
        for c in tcells:
            if c["source"] != "이월":
                continue
            for d, label, tag in [(rows, c["row_label"], c["b1"])] + [
                    (parts, p, m) for p, m in zip(c["col_label"].split(" / "), c["b1_dims"])]:
                cur = d.get(label)
                if cur is None:
                    d[label] = Decision("행" if d is rows else "열", label, "이월", tag, _options(tag, []), "이월")
                elif cur.source != "이월" and cur.recommended != tag:
                    cur.source = "이월+AI"
                    cur.checks.append(f"전년 태그({short(tag)})와 AI 추천이 다름")
                    cur.options = _options(cur.recommended, [tag] + cur.options)
        # 3) 칸 수 · 정답 · 코드 검사 (추천 태그로 칸을 채워 본 뒤)
        filled = []
        for c in tcells:
            r = rows[c["row_label"]]
            ps = [parts[p] for p in c["col_label"].split(" / ")]
            r.cells += 1
            for p in ps:
                p.cells += 1
            r.gold = r.gold or c["gold_concept"]
            for p, (_, g) in zip(ps, c["gold_dims"]):
                p.gold = p.gold or g
            filled.append({**c, "rec_concept": r.recommended, "rec_dims": [p.recommended for p in ps]})
        dup = duplicate_tags(filled, "rec_concept", "rec_dims")
        hit_rows, hit_parts = Counter(), Counter()
        for i in dup:
            hit_rows[filled[i]["row_label"]] += 1
            for p in filled[i]["col_label"].split(" / "):
                hit_parts[p] += 1
        for label, n in hit_rows.items():
            rows[label].checks.append(f"중복 태그 {n}칸 — 같은 표의 다른 행과 같은 태그")
        for label, n in hit_parts.items():
            parts[label].checks.append(f"중복 태그 {n}칸 — 다른 칸과 같은 태그")
        for r in rows.values():
            if spec.other_asset_check and other_asset(r.recommended):
                r.checks.append("유형자산 표에 다른 자산의 요소")
        for d in [*rows.values(), *parts.values()]:
            d.trust_high = spec.trust_high
        c0 = tcells[0]
        views.append(TableView(key[0], key[1], c0["company"], c0["prior_status"], tcells,
                               list(rows.values()), list(parts.values())))
    return sorted(views, key=lambda v: (v.company, v.scope))


def short(q: str | None) -> str:
    if q is None:
        return "(답 없음)"
    return "확장 필요" if q == EXTENSION else q.split(":")[-1]


def names(q: str | None, info: dict) -> str:
    if q in (None, EXTENSION):
        return ""
    return " · ".join(info.get(q, {}).get("names", [])[:2])


def apply(view: TableView, chosen: dict[tuple[str, str], str]) -> dict:
    """사람이 고른 것을 칸에 채워 다시 검사 — 승인 후에도 중복 태그가 남는지. chosen: (행/열, 라벨) → qname."""
    pick = lambda kind, label, d: chosen.get((kind, label), d.recommended)
    rows = {d.label: d for d in view.rows}
    parts = {d.label: d for d in view.parts}
    filled = [{**c, "rec_concept": pick("행", c["row_label"], rows[c["row_label"]]),
               "rec_dims": [pick("열", p, parts[p]) for p in c["col_label"].split(" / ")]} for c in view.cells]
    ext = sum(1 for f in filled if f["rec_concept"] == EXTENSION or EXTENSION in f["rec_dims"])
    return {"칸": len(filled), "중복 태그 칸": len(duplicate_tags(filled, "rec_concept", "rec_dims")), "확장 필요 칸": ext}


def save(view: TableView, chosen: dict[tuple[str, str], str], reviewer: str, out: Path = OUT) -> Path:
    """승인 기록 — 누가 언제 무엇을 추천대로 두었고 무엇을 바꿨나 (감사 증적처럼)."""
    from datetime import datetime
    recs = []
    for d in view.decisions:
        final = chosen.get((d.kind, d.label), d.recommended)
        recs.append({"kind": d.kind, "label": d.label, "source": d.source, "recommended": d.recommended,
                     "final": final, "action": "승인" if final == d.recommended else "수정",
                     "needs_human": d.needs_human, "checks": d.checks, "cells": d.cells})
    path = out / "approvals" / f"{view.rcept_no}_{view.scope}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"rcept_no": view.rcept_no, "scope": view.scope, "company": view.company,
                                "reviewer": reviewer, "saved_at": datetime.now().isoformat(timespec="seconds"),
                                "after_check": apply(view, chosen), "decisions": recs},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    return path
