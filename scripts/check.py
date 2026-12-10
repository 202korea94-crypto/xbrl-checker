"""
scripts/check.py — 저장된 숫자(data/facts)에 규칙 목록을 적용하고 결과를 보여 준다 [2-3, Arelle·인터넷 불필요]

사용:
  python -m scripts.check                       # data/facts/ 의 파일 전부
  python -m scripts.check --all                 # '일치'까지 전부 출력

민감도 검사(2-4): 일치한 결과마다 근거 숫자를 하나씩 일부러 바꿔 다시 돌려, 불일치로 바뀌는지 확인한다
  → 안 바뀌면 그 검사는 아무것도 확인하지 않는 '죽은 검사'

결과 파일: output/report_{공시}.json  (output/ 은 저장소에 안 올라감)
  - 어떤 규칙 버전·엔진 버전으로, 어떤 원본(접수번호·지문)을 검사했는지 함께 기록 → 재수행 가능
"""

import sys
from pathlib import Path

from app.engine.checks import run
from app.engine.sensitivity import check_liveness
from app.rules.loader import load_catalog
from app.settings import ROOT
from app.sources import fact_store

FACTS_DIR = ROOT / "data" / "facts"
OUTPUT_DIR = ROOT / "output"


def money(v) -> str:
    return "-" if v is None else f"{v / 1_000_000:,.0f}"


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    files = sorted(FACTS_DIR.glob("*.facts.json"))
    if not files:
        print("data/facts/ 가 비어 있습니다. 먼저 python -m scripts.build_facts")
        return 1
    catalog = load_catalog()
    loaded = [fact_store.load(p).factset for p in files]
    by_year = {(fs.filing.corp_code, fs.filing.fiscal_year): fs for fs in loaded}
    for path, factset in zip(files, loaded):
        # 같은 회사의 전년도 공시가 data/facts/ 에 있으면 X05(연속성)에 쓴다
        prior = by_year.get((factset.filing.corp_code, factset.filing.fiscal_year - 1))
        report = run(catalog, factset, prior=prior)
        f = factset.filing
        print(f"== {f.corp_name} {f.fiscal_year} (접수번호 {f.rcept_no}) · 규칙 {report.catalog_version} · 엔진 {report.engine_version}")
        if prior is not None:
            print(f"  전기 공시(X05 용): {prior.filing.fiscal_year} (접수번호 {prior.filing.rcept_no})")
        print(f"  {'규칙':4} {'일치':>4} {'불일치':>6} {'판단 불가':>9}")
        summary = report.summary()
        for rule in catalog.rules:                  # 결과가 없는 규칙도 보여 준다 (조용히 빠지지 않게)
            if rule.id in report.skipped_rules:
                print(f"  {rule.id:4} 실행 안 함 — {report.skipped_rules[rule.id]}")
            elif rule.id in summary:
                counts = summary[rule.id]
                print(f"  {rule.id:4} {counts.get('일치', 0):>4} {counts.get('불일치', 0):>6} {counts.get('판단 불가', 0):>9}")
            else:
                note = ("불일치 없음 (불일치만 기록하는 규칙)" if rule.kind in ("magnitude", "decimals", "nonnegative")
                        else "해당 계정 없음")
                print(f"  {rule.id:4}    -      -         -   {note}")

        shown = [r for r in report.results if "--all" in args or r.status != "일치"]
        if shown:
            print("  [상세] 단위: 백만 원")
        for r in shown:
            mark = {"일치": "✅", "불일치": "❌", "판단 불가": "❓"}[r.status]
            print(f"  {mark} {r.rule_id}{' [' + r.pattern + ']' if r.pattern else ''} {r.scope} {r.period_end} {r.equation}")
            if r.status != "판단 불가" and r.difference is not None:
                print(f"       실제 {money(r.actual)} / 계산 {money(r.expected)} / 차이 {money(r.difference)} "
                      f"(허용 {r.tolerance:,}원)")
            elif r.status != "판단 불가":                       # 한 칸만 보는 규칙(X06·X07·X10·X11): 값만
                print(f"       값 {money(r.actual)}")
            if r.reason:
                print(f"       {r.reason}")

        live = check_liveness(catalog, factset, report, prior)
        print(f"  민감도 검사: 일치 {live.results_checked}건의 근거 숫자 {live.perturbations}개를 하나씩 바꿔 "
              f"{live.caught}개 불일치로 잡힘 {'✅ 모두 살아 있는 검사' if live.all_live else '⚠ 약한 검사 있음'}")
        for d in live.dead[:5]:
            print(f"    - {d}")

        OUTPUT_DIR.mkdir(exist_ok=True)
        out = OUTPUT_DIR / f"report_{path.name.replace('.facts.json', '')}.json"
        out.write_text(report.model_dump_json(indent=1), encoding="utf-8")
        print(f"  결과 저장: output/{out.name}  (발견사항 {len(report.findings)}건)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
