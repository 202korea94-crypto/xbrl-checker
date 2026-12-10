"""
scripts/fetch.py — 회사 하나의 사업보고서 XBRL 원본을 data/raw/ 에 받아 둔다 [① 받기, 사용자 PC에서 실행]

사용:
  python -m scripts.fetch 005930              # 종목코드 (삼성전자), 사업연도 기본값 = 작년
  python -m scripts.fetch 삼성전자 --year 2025
  python -m scripts.fetch 005930 --force      # 이미 받았어도 다시 받기

저장되는 것 (data/raw/, 저장소에는 안 올라감):
  {corp_code}_{year}_{rcept_no}.zip     DART 가 준 원본 그대로 (절대 고치지 않음)
  {corp_code}_{year}_{rcept_no}.json    무엇을·언제·어디서 받았는지 기록 + 파일 지문(sha256)

왜 원본을 그대로 두고 기록까지 남기나?
  - 이후 단계는 전부 이 원본에서 출발한다. 원본이 같으면 결과도 같아야 재수행이 가능하다.
  - sha256 은 파일의 지문이다. 나중에 결과가 달라지면 "원본이 바뀌었나"를 지문 비교로 바로 확인할 수 있다.
  - DART 는 하루 호출 한도가 있으므로, 이미 받은 공시는 다시 받지 않는다 (--force 로만).
"""

import argparse
import hashlib
import io
import json
import sys
import zipfile
from datetime import datetime

from app.settings import get_settings
from app.sources.dart_client import DartClient, DartError, default_fiscal_year


def fetch(query: str, year: int, force: bool = False, client: DartClient | None = None, raw_dir=None,
          rcept_no: str | None = None) -> dict:
    """받아서 저장하고 기록(manifest)을 돌려준다. 테스트에서 client·raw_dir 을 바꿔 끼울 수 있게 인자로 받음.
    rcept_no 를 주면 '최신'이 아니라 바로 그 공시(원본 또는 특정 정정본)를 받는다 [6-1b]."""
    settings = get_settings()
    raw_dir = raw_dir or settings.raw_dir
    client = client or DartClient(settings.dart_api_key)

    corp = client.find_corp(query)
    if rcept_no:
        hits = [f for f in client.list_annual_versions(corp, year) if f.rcept_no == rcept_no]
        if not hits:
            raise ValueError(f"접수번호 {rcept_no} 는 {corp.corp_name} {year} 사업보고서(원본·정정본) 목록에 없습니다")
        filing = hits[0]
    else:
        filing = client.find_annual_report(corp, year)
    stem = f"{corp.corp_code}_{year}_{filing.rcept_no}"
    zip_path, meta_path = raw_dir / f"{stem}.zip", raw_dir / f"{stem}.json"

    if zip_path.exists() and meta_path.exists() and not force:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["skipped"] = True                 # 이미 있음 → DART 를 다시 부르지 않음
        return meta

    content = client.download_xbrl(filing)
    raw_dir.mkdir(parents=True, exist_ok=True)
    zip_path.write_bytes(content)
    meta = {
        "corp": corp.model_dump(), "fiscal_year": year, "filing": filing.model_dump(),
        "zip_file": zip_path.name, "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content),
        "files_in_zip": zipfile.ZipFile(io.BytesIO(content)).namelist(),
        "fetched_at": datetime.now().isoformat(timespec="seconds"), "source": "Open DART fnlttXbrl.xml",
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    meta["skipped"] = False
    return meta


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="DART 사업보고서 XBRL 원본 받기")
    p.add_argument("query", help="종목코드 6자리(추천) 또는 정확한 회사명")
    p.add_argument("--year", type=int, default=default_fiscal_year(), help="사업연도 (기본: 작년)")
    p.add_argument("--force", action="store_true", help="이미 받았어도 다시 받기")
    args = p.parse_args(argv)
    try:
        meta = fetch(args.query, args.year, args.force)
    except (DartError, ValueError) as e:
        print(f"[실패] {e}")
        return 1
    f = meta["filing"]
    print(f"{'[이미 있음]' if meta['skipped'] else '[받음]'} {meta['corp']['corp_name']} {meta['fiscal_year']} "
          f"— {f['report_nm']} (접수 {f['rcept_dt']}, 접수번호 {f['rcept_no']})")
    print(f"  파일: data/raw/{meta['zip_file']}  ({meta['bytes']:,} bytes)")
    print("  zip 안의 파일:")
    for name in meta["files_in_zip"]:
        print(f"    - {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
