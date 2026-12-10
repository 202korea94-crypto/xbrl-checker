"""
scripts/inject.py — 오류 심기 실험: 정상 공시에 오류를 하나씩 심고 엔진이 잡는지 잰다 [3-1]

사용:
  python -m scripts.inject                  # 가장 최근 공시 (전년도 공시가 있으면 X05 포함)
  python -m scripts.inject --sample 300     # 규칙 범위 밖 무작위 칸 수 (기본 200)
  python -m scripts.inject --seed 7         # 무작위 표본 바꾸기 (기본 42 — 같은 seed 면 같은 결과)
  python -m scripts.inject --inside 0       # 범위 안 칸 전부 (기본 200개 표본 — X09 로 범위 안이 600칸 넘게 늘어 3-1c 부터 표본)

두 집단을 따로 잰다 (섞으면 숫자가 의미 없어짐)
  범위 안 : 정상 검사에서 근거로 쓰인 칸 전부 = 규칙이 '보는' 칸 → 여기서 놓치면 규칙·엔진의 약점
  범위 밖 : 나머지 숫자 칸 중 무작위 표본 (대부분 주석) → 여기 탐지율 = 지금 규칙이 공시 전체를 얼마나 덮는가

결과: 화면 표 + output/inject_{공시}.json (정답지 = 심은 오류 목록 + 판정 전부)
"""

from __future__ import annotations

import json
import random
import sys
from collections import Counter

from app.engine.checks import run
from app.evaluation.mutations import KINDS, NotApplicable, apply
from app.evaluation.scoring import Outcome, evidence_ids, judge
from app.rules.loader import load_catalog
from app.settings import ROOT
from app.sources import fact_store

FACTS_DIR = ROOT / "data" / "facts"
OUTPUT_DIR = ROOT / "output"
VERDICTS = ("탐지", "신호", "놓침", "엉뚱함")


def _arg(args, name, default):
    return int(args[args.index(name) + 1]) if name in args else default


def pick_partner(facts, i, rng) -> int | None:
    """행바꿈 상대: 같은 context(같은 scope·기간·조건 = 같은 표의 같은 열)의 다른 계정, 값이 다른 것."""
    f = facts[i]
    cands = [j for j, g in enumerate(facts)
             if j != i and g.context_id == f.context_id and g.unit == f.unit
             and g.concept != f.concept and g.value != f.value]
    return rng.choice(cands) if cands else None


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    sample, seed, inside_n = _arg(args, "--sample", 200), _arg(args, "--seed", 42), _arg(args, "--inside", 200)
    loaded = [fact_store.load(p).factset for p in sorted(FACTS_DIR.glob("*.facts.json"))]
    if not loaded:
        print("data/facts/ 가 비어 있습니다. 먼저 python -m scripts.build_facts")
        return 1
    factset = max(loaded, key=lambda fs: fs.filing.fiscal_year)
    prior = next((fs for fs in loaded if fs.filing.corp_code == factset.filing.corp_code
                  and fs.filing.fiscal_year == factset.filing.fiscal_year - 1), None)
    catalog = load_catalog()
    baseline = run(catalog, factset, prior=prior)
    if baseline.findings:
        print(f"⚠ 정상 공시에 이미 불일치 {len(baseline.findings)}건 — 기준선이 깨끗하지 않으면 판정이 흐려집니다")

    used = evidence_ids(baseline)
    inside = [i for i, f in enumerate(factset.facts) if (f.context_id, f.concept) in used]
    rest = [i for i, f in enumerate(factset.facts) if (f.context_id, f.concept) not in used]
    rng = random.Random(seed)
    outside = sorted(rng.sample(rest, min(sample, len(rest))))
    if inside_n and len(inside) > inside_n:
        inside = sorted(rng.sample(inside, inside_n))

    f = factset.filing
    print(f"== 오류 심기 실험: {f.corp_name} {f.fiscal_year} (접수번호 {f.rcept_no}) · 규칙 {catalog.version}"
          f"{' · 전기 공시 ' + str(prior.filing.fiscal_year) if prior else ' · 전기 공시 없음(X05 제외)'}")
    print(f"   숫자 칸 {len(factset.facts):,}개 중 규칙 범위 안 {len(used)}개 → 표본 {len(inside)}개 / "
          f"범위 밖 표본 {len(outside)}개 (seed {seed})")

    outcomes: list[Outcome] = []
    skipped = Counter()
    for kind in KINDS:
        for group, idxs in (("안", inside), ("밖", outside)):
            for i in idxs:
                partner = pick_partner(factset.facts, i, rng) if kind == "행바꿈" else None
                try:
                    mutated, m = apply(factset, kind, i, partner)
                except NotApplicable:
                    skipped[(kind, group)] += 1
                    continue
                p = factset.facts[partner] if partner is not None else None
                out = judge(m, baseline, run(catalog, mutated, prior=prior), in_scope=(group == "안"),
                            partner_ctx=(p.context_id, p.concept) if p else None)
                outcomes.append(out)

    # ---- 표: 오류 종류 × 집단 ----
    print("\n   오류 종류   집단   심음   탐지   신호   놓침  엉뚱함   탐지율   (건너뜀: 심을 수 없는 칸)")
    for kind in KINDS:
        for group in ("안", "밖"):
            rows = [o for o in outcomes if o.mutation.kind == kind and o.in_scope == (group == "안")]
            c = Counter(o.verdict for o in rows)
            rate = f"{c['탐지'] / len(rows):6.0%}" if rows else "     -"
            print(f"   {kind:8} 범위{group}  {len(rows):5}  {c['탐지']:5}  {c['신호']:5}  {c['놓침']:5}  {c['엉뚱함']:5}  "
                  f"{rate}   ({skipped[(kind, group)]})")

    # ---- 범위 안인데 놓친 것: 규칙·엔진의 약점 후보 ----
    missed = [o for o in outcomes if o.in_scope and o.verdict == "놓침"]
    if missed:
        print(f"\n   [범위 안인데 놓침 {len(missed)}건] 종류별 예시")
        for kind in KINDS:
            ex = [o.mutation for o in missed if o.mutation.kind == kind]
            if ex:
                m = ex[0]
                print(f"   - {kind} {len(ex)}건, 예: {m.label or m.concept} [{m.scope} {m.period}] {m.before} → {m.after}")
    wrong = [o for o in outcomes if o.verdict == "엉뚱함"]
    print(f"\n   엉뚱함(다른 칸을 탓함): {len(wrong)}건 {'✅' if not wrong else '⚠ 확인 필요'}")

    OUTPUT_DIR.mkdir(exist_ok=True)
    path = OUTPUT_DIR / f"inject_{f.corp_code}_{f.fiscal_year}_{f.rcept_no}.json"
    path.write_text(json.dumps({
        "filing": f.model_dump(mode="json"), "catalog_version": catalog.version, "seed": seed,
        "inside": len(inside), "outside_sample": len(outside),
        "skipped": {f"{k}/{g}": n for (k, g), n in skipped.items()},
        "outcomes": [o.model_dump(mode="json") for o in outcomes],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"   정답지·판정 저장: output/{path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
