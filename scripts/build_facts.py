"""
scripts/build_facts.py — zip 을 Arelle 로 한 번 읽어 data/facts/ 에 저장한다 [1-3, 사용자 PC에서 실행]

사용:
  python -m scripts.build_facts                  # data/raw/ 의 zip 전부 (이미 저장된 것은 건너뜀)
  python -m scripts.build_facts data/raw/xxx.zip
  python -m scripts.build_facts --force          # 이미 있어도 다시 만들기
  python -m scripts.build_facts --versions       # 정정 버전들(data/raw/versions/) → data/facts/versions/ [3-1b]

저장 후 바로 다시 불러와, 숫자가 하나도 바뀌지 않았는지(왕복 검사) 확인한다.
"""

import sys
from pathlib import Path

from app.settings import ROOT, get_settings
from app.sources import fact_store
from app.sources.arelle_loader import load_factset

FACTS_DIR = ROOT / "data" / "facts"


def facts_dir_for(zip_path: Path) -> Path:
    """data/raw/versions/x.zip → data/facts/versions/ 처럼 하위 폴더를 그대로 따라간다 [3-1b]
    (정정 버전들을 일반 공시와 섞지 않기 위해 — check·inject 는 data/facts/ 바로 아래만 본다)."""
    raw = get_settings().raw_dir.resolve()
    try:
        sub = zip_path.resolve().parent.relative_to(raw)
    except ValueError:
        sub = Path()
    return FACTS_DIR / sub


def build(zip_path: Path, force: bool = False) -> str:
    out = fact_store.facts_path(zip_path, facts_dir_for(zip_path))
    if out.exists() and not force:
        try:
            stored = fact_store.load(out, zip_path)
            return f"[이미 있음] {out.name} — 숫자 {len(stored.factset.facts):,}개"
        except fact_store.StaleFactsError as e:
            print(f"  기존 파일을 다시 만듭니다: {e}")

    import arelle.Version
    factset, report = load_factset(zip_path, ROOT / ".arelle_cache")
    if report.io_errors:
        return f"[중단] 택소노미 내려받기 실패 {report.io_errors}개 — 불완전한 결과는 저장하지 않습니다"
    summary = {"facts_total": report.facts_total, "numeric_total": report.numeric_total,
               "converted": report.converted, "skipped": dict(report.skipped)}
    fact_store.save(factset, summary, out, arelle.Version.__version__)

    again = fact_store.load(out, zip_path).factset                 # 왕복 검사
    same = again.facts == factset.facts and again.filing == factset.filing
    size_mb = out.stat().st_size / 1_000_000
    return (f"[저장] {out.name} ({size_mb:.1f} MB) — 숫자 {len(factset.facts):,}개, "
            f"왕복 검사 {'✅ 모두 같음' if same else '❌ 다름'}")


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    raw = get_settings().raw_dir / ("versions" if "--versions" in args else "")
    paths = [Path(a) for a in args if not a.startswith("--")] or sorted(raw.glob("*.zip"))
    if not paths:
        print("data/raw/ 에 zip 이 없습니다. 먼저 python -m scripts.fetch 005930")
        return 1
    for p in paths:
        print(build(p, force="--force" in args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
