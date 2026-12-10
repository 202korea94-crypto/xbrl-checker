"""
scripts/fetch_versions.py — 정정된 사업보고서의 '모든 버전'(원본 + 정정본) XBRL 을 받는다 [3-1b, 사용자 PC에서 실행]

사용:
  python -m scripts.fetch_versions 375500 006360 --year 2025      # 종목코드(추천) 또는 정확한 회사명
  python -m scripts.fetch_versions --preset            # 1차 묶음 5곳 (아래 PRESETS["1"])
  python -m scripts.fetch_versions --preset 2 --with-prior   # 3-2 추가 11곳 + 전년도 사업보고서 (X05·X09 용)
  python -m scripts.fetch_versions --preset all --with-prior

왜?
  정정본에서 고쳐진 칸 = "실제로 틀렸던 칸"(진짜 정답). 원본에 체커를 돌려 그 칸을 미리 잡았는지 재면
  우리가 심은 오류(3-1)가 아닌 '현실의 오류'에 대한 탐지율이 나온다.

저장: data/raw/versions/{corp_code}_{year}_{rcept_no}.zip (+ .json 기록: 몇 번째 버전인지, 보고서 이름)
  - data/raw/ 바로 아래가 아니라 versions/ 에 둔다 → 일반 검사(check·inject)가 같은 해 공시 여러 개를 섞지 않게
  - XBRL 이 없는 버전(정정 때 XBRL 을 다시 내지 않은 경우 등)은 기록만 하고 넘어간다
  - 이미 받은 버전은 다시 받지 않는다 (하루 호출 한도)
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime

from app.settings import get_settings
from app.sources.dart_client import DartClient, DartError
from scripts.fetch import fetch

# 다른 대화의 정정사유 분석(2026-12-09)에서 'XBRL 태깅 오류' 또는 '단위·통화 오류'로 정정한 것이 확인된 회사 중 일부.
# 재무제표 자체를 재작성한 회사(삼성에피스홀딩스·부방·디와이디)는 제외 — 그건 태깅 오류가 아님.
# DART 의 회사명 표기가 영문/한글로 갈릴 수 있어(예: DL이앤씨) 종목코드로 지정한다.
# (종목코드, 기대하는 회사명). 종목코드를 잘못 적으면 엉뚱한 회사를 받게 되므로, 받은 회사명이 기대와 다르면 건너뛴다.
PRESETS = {
    "1": [("375500", "DL이앤씨"),      # 2차 정정 "XBRL 상의 단순 오기 정정", 300칸
          ("006360", "GS건설"),        # XBRL 태깅 오류
          ("005420", "코스모화학"),    # XBRL 태깅 오류 + 단위·통화 오류
          ("237690", "에스티팜"),      # 단위·통화 오류
          ("365340", "성일하이텍")],   # 단위·통화 오류
    # 3-2: 같은 정정사유 분석에서 XBRL 태깅 오류(8곳)·단위·통화 오류(3곳)가 확인된 나머지 회사
    "2": [("036530", "SNT홀딩스"), ("001570", "금양"), ("099320", "쎄트렉아이"), ("002030", "아세아"),
          ("119610", "인터로조"), ("053620", "태양"), ("008420", "문배철강"), ("041440", "현대에버다임"),
          ("091580", "상신이디피"), ("088260", "이리츠코크렙"), ("005070", "코스모신소재")],
}
PRESET = [code for code, _ in PRESETS["1"]]          # 예전 이름 (호환)


def same_name(actual: str, expected: str) -> bool:
    """DART 표기와 기대 이름이 같은 회사인가 — 공백·(주)·대소문자 차이는 무시."""
    norm = lambda x: x.replace(" ", "").replace("(주)", "").replace("㈜", "").lower()
    a, e = norm(actual), norm(expected)
    return a == e or e in a or a in e


def fetch_versions(query: str, year: int, client: DartClient, out_dir, expected: str | None = None) -> list[dict]:
    corp = client.find_corp(query)
    if expected and not same_name(corp.corp_name, expected):
        raise DartError("100", f"종목코드 {query} 는 '{corp.corp_name}' — 기대한 '{expected}' 와 달라 건너뜀 (코드를 확인하세요)")
    versions = client.list_annual_versions(corp, year)
    rows = []
    for i, filing in enumerate(versions):
        stem = f"{corp.corp_code}_{year}_{filing.rcept_no}"
        zip_path, meta_path = out_dir / f"{stem}.zip", out_dir / f"{stem}.json"
        row = {"corp": corp.model_dump(), "fiscal_year": year, "version": i, "versions_total": len(versions),
               "filing": filing.model_dump(), "zip_file": zip_path.name}
        if meta_path.exists():
            rows.append(json.loads(meta_path.read_text(encoding="utf-8")) | {"skipped": True})
            continue
        try:
            content = client.download_xbrl(filing)
        except DartError as e:
            row |= {"xbrl": False, "note": str(e)}
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            zip_path.write_bytes(content)
            row |= {"xbrl": True, "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
        row |= {"fetched_at": datetime.now().isoformat(timespec="seconds"), "source": "Open DART fnlttXbrl.xml"}
        out_dir.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
        rows.append(row | {"skipped": False})
    return rows


def fetch_prior(query: str, year: int, client: DartClient, raw_dir) -> str:
    """전년도 사업보고서 — 최종 정정본에 XBRL 이 없으면(정정 때 XBRL 을 다시 내지 않음) 그 앞 버전으로 내려간다.
    3-1d: GS건설 2024 최종 정정본이 'XBRL 없음(013)'이었음. 어느 버전을 썼는지 결과에 적는다."""
    try:
        meta = fetch(query, year, client=client, raw_dir=raw_dir)
        return f"{meta['filing']['report_nm']} [{'이미 있음' if meta['skipped'] else '받음'}]"
    except DartError as first:
        corp = client.find_corp(query)
        for filing in reversed(client.list_annual_versions(corp, year)[:-1]):    # 최종본은 방금 실패
            stem = f"{corp.corp_code}_{year}_{filing.rcept_no}"
            if (raw_dir / f"{stem}.zip").exists():
                return f"{filing.report_nm} {filing.rcept_dt} [이미 있음 — 최종본 XBRL 없음]"
            try:
                content = client.download_xbrl(filing)
            except DartError:
                continue
            raw_dir.mkdir(parents=True, exist_ok=True)
            (raw_dir / f"{stem}.zip").write_bytes(content)
            meta = {"corp": corp.model_dump(), "fiscal_year": year, "filing": filing.model_dump(),
                    "zip_file": f"{stem}.zip", "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content),
                    "note": f"최종 정정본 XBRL 없음({first.status}) → 이 버전 사용",
                    "fetched_at": datetime.now().isoformat(timespec="seconds"), "source": "Open DART fnlttXbrl.xml"}
            (raw_dir / f"{stem}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            return f"{filing.report_nm} {filing.rcept_dt} [받음 — 최종본 XBRL 없어 이 버전 사용]"
        return f"[실패] XBRL 이 있는 버전 없음 ({first})"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="정정된 사업보고서의 모든 버전 XBRL 받기")
    p.add_argument("queries", nargs="*", help="회사명(정확히) 또는 종목코드")
    p.add_argument("--year", type=int, default=2025)
    p.add_argument("--preset", nargs="?", const="1", choices=[*PRESETS, "all"],
                   help="미리 정한 회사 묶음: 1(5곳) / 2(11곳) / all")
    p.add_argument("--with-prior", action="store_true", help="전년도 사업보고서(최종 정정본)도 받기 — 연속성 규칙용")
    args = p.parse_args(argv)
    chosen = [] if not args.preset else (
        [x for k in PRESETS for x in PRESETS[k]] if args.preset == "all" else PRESETS[args.preset])
    queries = [(q, None) for q in args.queries] + chosen
    if not queries:
        p.print_help()
        return 1
    settings = get_settings()
    try:
        client = DartClient(settings.dart_api_key)
    except ValueError as e:
        print(f"[실패] {e}")
        return 1
    out_dir = settings.raw_dir / "versions"
    for q, expected in queries:
        try:
            rows = fetch_versions(q, args.year, client, out_dir, expected)
        except DartError as e:
            print(f"[실패] {q}: {e}")
            continue
        if not rows:
            print(f"[없음] {q}: {args.year} 사업보고서를 찾지 못함")
            continue
        print(f"== {rows[0]['corp']['corp_name']} {args.year}: 버전 {len(rows)}개")
        for r in rows:
            mark = "이미 있음" if r["skipped"] else ("받음" if r.get("xbrl") else "XBRL 없음")
            print(f"   v{r['version']} {r['filing']['rcept_dt']} {r['filing']['report_nm']:28} [{mark}]")
        if sum(1 for r in rows if r.get("xbrl")) < 2:
            print("   ⚠ XBRL 이 있는 버전이 2개 미만 → 비교 불가")
        if args.with_prior:
            print(f"   전년도 {args.year - 1}: {fetch_prior(q, args.year - 1, client, settings.raw_dir)}")
    print("\n다음: python -m scripts.build_facts --versions"
          + ("  →  python -m scripts.build_facts" if args.with_prior else "") + "  →  python -m scripts.diff_versions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
