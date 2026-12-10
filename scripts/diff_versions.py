"""
scripts/diff_versions.py — 실제 정정공시로 체커 성능 재기 [3-1b]

사용:
  python -m scripts.diff_versions            # data/facts/versions/ 의 회사 전부
  python -m scripts.diff_versions --list     # 바뀐 칸 목록도 회사별로 20개씩 출력

회사마다
  1. 첫 버전(원본)과 마지막 버전(최종 정정본)의 숫자 칸 비교 → 실제로 고쳐진 칸 = 정답지
  2. 원본에 체커(X01~X06)를 돌림 → 고쳐진 칸이 '불일치'의 근거로 잡혔나 (탐지) / '판단 불가' 근거였나 (신호)
  3. 정정본에도 체커를 돌림 → 원본의 불일치가 정정 후 사라졌나 (체커가 맞게 짚었다는 또 다른 증거)

전년도 공시가 data/facts/ 에 있으면(scripts.fetch {종목코드} --year 2024 → build_facts) X05·X09(연속성)도 쓴다.
원본·정정본 모두 같은 전년도 공시와 비교 → 같은 조건으로 잼.
결과: 화면 표 + output/corrections_eval.json
"""

import json
import sys
from collections import Counter

from app.engine.checks import run
from app.evaluation.diff import diff
from app.rules.loader import load_catalog
from app.settings import ROOT
from app.sources import fact_store

VERSIONS_DIR = ROOT / "data" / "facts" / "versions"
OUTPUT_DIR = ROOT / "output"
KINDS = ("부호", "단위", "소액", "금액", "decimals", "재태깅", "삭제", "추가", "기타")


def _ids(report, status):
    return {(e.context_id, e.concept) for r in report.results if r.status == status for e in r.evidence}


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    files = sorted(VERSIONS_DIR.glob("*.facts.json"))
    if not files:
        print("data/facts/versions/ 가 비어 있습니다. 먼저 scripts.fetch_versions → scripts.build_facts --versions")
        return 1
    by_corp: dict[str, list] = {}
    for p in files:
        fs = fact_store.load(p).factset
        by_corp.setdefault(fs.filing.corp_code, []).append(fs)
    catalog = load_catalog()
    priors = {(fs.filing.corp_code, fs.filing.fiscal_year): fs
              for fs in (fact_store.load(p).factset for p in sorted((ROOT / "data" / "facts").glob("*.facts.json")))}

    total = Counter()
    saved = []
    print(f"== 실제 정정공시로 측정 · 규칙 {catalog.version}")
    print(f"   {'회사':12} {'바뀐 칸':>6} {'본문':>5} {'범위 안':>6} {'탐지':>5} {'신호':>5} "
          f"{'원본 불일치':>10} {'정정 후 사라짐':>12}")
    for corp, versions in by_corp.items():
        versions.sort(key=lambda fs: fs.filing.rcept_no)
        if len(versions) < 2:
            print(f"   {versions[0].filing.corp_name:12} 버전 1개 — 비교 불가")
            continue
        orig, last = versions[0], versions[-1]
        changes = diff(orig, last)
        prior = priors.get((orig.filing.corp_code, orig.filing.fiscal_year - 1))
        rep_o, rep_c = run(catalog, orig, prior=prior), run(catalog, last, prior=prior)
        found, unknown, used = _ids(rep_o, "불일치"), _ids(rep_o, "판단 불가"), {
            (e.context_id, e.concept) for r in rep_o.results for e in r.evidence}

        rows = []
        for c in changes:
            k = (c.context_id, c.concept)
            verdict = ("탐지" if k in found else "신호" if k in unknown else
                       "놓침(범위 안)" if k in used else "범위 밖" if c.context_id else "추가(원본에 칸 없음)")
            rows.append({"change": c.model_dump(mode="json"), "verdict": verdict})
        keyf = lambda r: (r.rule_id, r.equation, r.scope, r.period_end)
        fixed = [r for r in rep_o.findings if keyf(r) not in {keyf(x) for x in rep_c.findings}]
        v = Counter(r["verdict"] for r in rows)
        name = orig.filing.corp_name + ("" if prior else " *")
        print(f"   {name:12} {len(changes):6} {sum(c.body for c in changes):5} "
              f"{v['탐지'] + v['신호'] + v['놓침(범위 안)']:6} {v['탐지']:5} {v['신호']:5} "
              f"{len(rep_o.findings):10} {len(fixed):12}")
        total.update({"바뀐 칸": len(changes), "탐지": v["탐지"], "신호": v["신호"], "범위 안": v['탐지'] + v['신호'] + v['놓침(범위 안)'],
                      "원본 불일치": len(rep_o.findings), "사라짐": len(fixed)})
        total.update(Counter(f"종류:{c.kind}" for c in changes))
        total.update(Counter(f"경보:{r.rule_id}" for r in rep_o.findings))
        total.update(Counter(f"사라짐:{r.rule_id}" for r in fixed))
        total.update(Counter(f"탐지종류:{c['change']['kind']}" for c in rows if c["verdict"] == "탐지"))
        total["회사"] += 1
        by_rule = Counter(r.rule_id for r in rep_o.findings)
        pats = Counter(r.pattern for r in rep_o.findings if r.pattern)
        caught_by = Counter(rid for r in rows if r["verdict"] == "탐지" for rid in
                            {f.rule_id for f in rep_o.findings
                             if any((e.context_id, e.concept) == (r["change"]["context_id"], r["change"]["concept"]) for e in f.evidence)})
        if by_rule:
            print("      규칙별 원본 불일치: " + ", ".join(f"{k} {v}" for k, v in sorted(by_rule.items()))
                  + " / 그중 실제 고쳐진 칸을 짚은 규칙: " + (", ".join(f"{k} {v}칸" for k, v in sorted(caught_by.items())) or "없음"))
        if pats:
            print("      연속성 불일치 모양: " + ", ".join(f"{k} {v}" for k, v in pats.most_common()))
        # 사람이 먼저 볼 것부터: 규모·범위(X07·X08) → 행 뒤바뀜·부호 반대 → 나머지
        order = {"": 0, "행 뒤바뀜": 1, "부호 반대": 2, "단위": 3, "같은 금액 다른 계정": 4, "기타": 5, "소액": 6}
        for r in sorted(rep_o.findings, key=lambda x: order.get(x.pattern, 9))[:8]:
            print(f"      ❌ 원본 {r.rule_id}{' [' + r.pattern + ']' if r.pattern else ''} {r.scope} {r.period_end} {r.equation[:90]} — "
                  f"{'차이 ' + format(r.difference, ',') if r.difference is not None else '값 ' + format(r.actual, ',')}"
                  f" {'→ 정정 후 사라짐 ✅' if r in fixed else '→ 정정 후에도 남음'}")
        if "--list" in args:
            # 같은 계정·같은 종류끼리 묶어 많은 순으로 (칸 하나씩 나열하면 한 유형이 화면을 다 차지함)
            num = lambda v: "-" if v is None else f"{v:,}"
            groups: dict[tuple, list] = {}
            for c in changes:
                groups.setdefault((c.kind, c.body, c.label or c.concept, c.unit), []).append(c)
            for (kind, body, label, unit), cs in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:15]:
                c = cs[0]
                dec = f", decimals {c.decimals_before}→{c.decimals_after}" if c.decimals_before != c.decimals_after else ""
                print(f"      {len(cs):4}칸 [{kind}] {label[:30]} ({'본문' if body else '주석'}, {unit}) "
                      f"예: {num(c.before)} → {num(c.after)}{dec}")
        saved.append({"corp": name, "original": orig.filing.model_dump(mode="json"),
                      "corrected": last.filing.model_dump(mode="json"), "versions": len(versions),
                      "changes": rows, "original_findings": [r.model_dump(mode="json") for r in rep_o.findings],
                      "fixed_findings": len(fixed)})

    kinds = Counter({k.split(":")[1]: n for k, n in total.items() if k.startswith("종류:")})
    print("   (* 전년도 공시 없음 → X05·X09 실행 안 함)")
    print(f"\n   합계: 바뀐 칸 {total['바뀐 칸']:,} · 그중 규칙 범위 안 {total['범위 안']} · 탐지 {total['탐지']} · 신호 {total['신호']}")
    print(f"   원본 불일치 {total['원본 불일치']}건 중 정정 후 사라짐 {total['사라짐']}건")
    print("   바뀐 칸 종류: " + ", ".join(f"{k} {kinds[k]}" for k in KINDS if kinds[k]))
    # 3-2: 회사가 늘어나면 '규칙별로' 봐야 한다 — 어느 규칙의 경보가 실제 정정과 맞았나
    print(f"\n   [규칙별] 회사 {total['회사']}곳 · 원본 경보 → 정정 후 사라진 경보 (= 회사가 실제로 고친 곳을 짚음)")
    for rid in sorted({k.split(":")[1] for k in total if k.startswith("경보:")}):
        n, fx = total[f"경보:{rid}"], total[f"사라짐:{rid}"]
        print(f"     {rid}  경보 {n:4}  사라짐 {fx:4}  ({fx / n:5.0%})")
    print("   [바뀐 칸 종류별 탐지] " + ", ".join(
        f"{k} {total['탐지종류:' + k]}/{kinds[k]}" for k in KINDS if kinds[k]))
    print("   * X09 경보는 정정이 '이번 공시'만 고치므로 사라짐 비율이 낮게 나옴 — 모양(행 뒤바뀜·부호 반대)을 함께 볼 것 (E5·E6)")
    OUTPUT_DIR.mkdir(exist_ok=True)
    out = OUTPUT_DIR / "corrections_eval.json"
    out.write_text(json.dumps({"catalog_version": catalog.version, "companies": saved}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"   정답지·판정 저장: output/{out.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
