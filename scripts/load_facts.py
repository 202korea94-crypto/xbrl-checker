"""
scripts/load_facts.py — zip 을 읽어 Fact 로 바꾼 결과를 확인한다 [1-2 완료 기준 확인용]

사용:
  python -m scripts.load_facts                    # data/raw/ 의 첫 번째 zip
  python -m scripts.load_facts data/raw/xxx.zip

0-3 의 직접 집계(Arelle 없이 원본 XML 을 센 값)와 비교해서, 읽기 과정에서 빠지거나 더해진 숫자가 없는지 본다.
"""

import collections
import sys
from datetime import date
from pathlib import Path

from app.settings import ROOT, get_settings
from app.sources.arelle_loader import load_factset
from scripts.inspect_zip import inspect_zip


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    paths = [Path(a) for a in args if not a.startswith("--")] or sorted(get_settings().raw_dir.glob("*.zip"))[:1]
    if not paths:
        print("data/raw/ 에 zip 이 없습니다. 먼저 python -m scripts.fetch 005930")
        return 1
    zip_path = paths[0]
    factset, report = load_factset(zip_path, ROOT / ".arelle_cache", offline="--offline" in args)
    direct = inspect_zip(zip_path)["instance"]                  # 0-3 방식 직접 집계

    f = factset.filing
    body = [x for x in factset.facts if x.is_statement_body]
    print(f"== {f.corp_name} {f.fiscal_year} (접수번호 {f.rcept_no})")
    print(f"  택소노미 내려받기 실패: {report.io_errors}개")
    print(f"  값 {report.facts_total:,} → 숫자 {report.numeric_total:,} → Fact 변환 {report.converted:,}")
    print(f"  빠진 것(이유별): {dict(report.skipped) or '없음'}")
    for reason, ex in report.skipped_examples.items():
        print(f"    - {reason} 예: {ex[:120]}")
    print("  [0-3 직접 집계와 비교]")
    for label, ours, theirs in [("숫자", report.numeric_total, direct["numeric"]),
                                ("본문 후보(연결/별도 조건만)", len(body), direct["numeric_only_cs_axis"])]:
        print(f"    {label}: 읽기 {ours:,} / 직접 {theirs:,}  {'✅' if ours == theirs else '❌ 다름'}")
    print(f"  scope 분포: {dict(collections.Counter(x.scope for x in factset.facts))}")
    print(f"  출처 분포: {dict(collections.Counter(x.source for x in factset.facts))}")

    print("  [예시: 연결 재무상태표 핵심 숫자]")
    year_end = date(f.fiscal_year, 12, 31)
    for concept in ("ifrs-full:Assets", "ifrs-full:Liabilities", "ifrs-full:Equity"):
        for x in factset.find(concept, "연결", year_end):
            print(f"    {x}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
