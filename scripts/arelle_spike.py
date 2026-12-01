"""
scripts/arelle_spike.py — Arelle 시험 운전 [0-4, 갈림길 확인용. 사용자 PC(인터넷 필요)에서 실행]

사용:
  python -m scripts.arelle_spike                     # data/raw/ 의 첫 번째 zip
  python -m scripts.arelle_spike data/raw/xxx.zip
  python -m scripts.arelle_spike --offline           # 인터넷 없이 (택소노미 미설치 상태 확인용)

확인하는 것 (완료 기준)
  1. Arelle 이 zip 안의 instance 를 열 수 있나
  2. 바깥 택소노미 15개(dart.fss.or.kr, xbrl.org)를 내려받아 계정 정의까지 붙나
     → 붙었으면 계정마다 한글 이름(라벨)이 보이고, '정의를 못 찾음' 류 에러가 없어야 한다
  3. 숫자 개수가 0-3 의 직접 집계(값 5,534개)와 같은가 — 다르면 어딘가 빠지거나 더해진 것
  4. 택소노미 합계 공식(_cal)으로 Arelle 이 계산 검증을 하면 불일치가 몇 개 나오나 (Calculations 1.1 반올림 기준)

처음 실행은 택소노미를 내려받느라 몇 분 걸릴 수 있다. 내려받은 것은 .arelle_cache/ 에 저장돼 다음부터 빠르다.
(.arelle_cache/ 는 .gitignore 에 있어 저장소에 안 올라감)
"""

import collections
import sys
import time
import zipfile
from pathlib import Path

from arelle.api.Session import Session
from arelle.RuntimeOptions import RuntimeOptions

from app.settings import ROOT, get_settings

CACHE = ROOT / ".arelle_cache"


def entry_point(zip_path: Path) -> str:
    """Arelle 은 'zip경로/안의파일' 형태로 zip 안의 파일을 바로 열 수 있다."""
    with zipfile.ZipFile(zip_path) as z:
        instance = next(n for n in z.namelist() if n.endswith(".xbrl"))
    return f"{zip_path.resolve()}/{instance}"


def run(zip_path: Path, offline: bool = False) -> dict:
    options = RuntimeOptions(
        entrypointFile=entry_point(zip_path),
        validate=True,                     # XBRL 규격 검증 + 계산 검증
        calcs="c11r",                      # Calculations 1.1, 반올림 기준 (반올림 때문에 생기는 오탐을 줄인 방식)
        cacheDirectory=str(CACHE),
        internetConnectivity="offline" if offline else "online",
        labelLang="ko",
        keepOpen=True,                     # 실행 후에도 읽은 결과(모델)를 꺼내 볼 수 있게 열어 둠
    )
    started = time.perf_counter()
    with Session() as session:              # Arelle 은 한 프로세스에 한 세션만 (4-2 에서 다룰 제약)
        ok = session.run(options, logFileName="logToStructuredMessage")
        messages = session.get_log_messages()
        models = session.get_models()
        result = {"ok": ok, "seconds": round(time.perf_counter() - started, 1), "models": len(models)}
        if models:
            m = models[0]
            facts = list(m.facts)
            numeric = [f for f in facts if f.isNumeric]
            assets = [f for f in numeric if f.qname is not None and f.qname.localName == "Assets"]
            result.update({
                "facts": len(facts), "numeric": len(numeric), "contexts": len(m.contexts),
                "concepts_known": sum(1 for f in facts if f.concept is not None),
                "label_example": assets[0].concept.label(lang="ko") if assets and assets[0].concept is not None else None,
            })
    # Arelle 구조화 로그 한 건 = {"levelname": "ERROR", "messageCode": "IOerror", "msg": "...", "refs": [...]}
    levels = collections.Counter(msg.get("levelname", "?") for msg in messages)
    codes = collections.Counter(msg.get("messageCode", "?") for msg in messages)
    calc = [msg for msg in messages if "calc" in str(msg.get("messageCode", "")).lower()]
    downloads_failed = [m for m in messages if m.get("messageCode") == "IOerror"]
    result.update({
        "levels": dict(levels), "top_codes": codes.most_common(8),
        "io_errors": len(downloads_failed),
        "calc_messages": len(calc), "calc_examples": [str(m.get("msg", ""))[:220] for m in calc[:3]],
        "errors": [f"[{m.get('messageCode')}] {str(m.get('msg', ''))[:200]}" for m in messages
                   if m.get("levelname") == "ERROR"][:5],
    })
    return result


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    paths = [Path(a) for a in args if not a.startswith("--")] or sorted(get_settings().raw_dir.glob("*.zip"))[:1]
    if not paths:
        print("data/raw/ 에 zip 이 없습니다. 먼저 python -m scripts.fetch 005930")
        return 1
    r = run(paths[0], offline="--offline" in args)
    print(f"== Arelle 시험 운전: {paths[0].name}  ({r['seconds']}초)")
    print(f"  열기 성공: {r['ok']} / 모델 {r['models']}개")
    if r["models"]:
        print(f"  값 {r['facts']:,}개 (숫자 {r['numeric']:,}) · context {r['contexts']:,}개  ← 0-3 직접 집계: 값 5,534 / 숫자 4,869 / context 1,637")
        print(f"  계정 정의를 찾은 값 {r['concepts_known']:,} / {r['facts']:,}  ← 같아야 택소노미가 다 붙은 것")
        print(f"  라벨 예시 (Assets → 한글): {r['label_example']}")
    print(f"  택소노미 내려받기 실패(IOerror): {r['io_errors']}개  ← 0이어야 함")
    print(f"  로그 수준별: {r['levels']}")
    print(f"  많이 나온 메시지 코드: {r['top_codes']}")
    print(f"  계산 검증 메시지: {r['calc_messages']}개")
    for e in r["calc_examples"]:
        print(f"    - {e}")
    if r["errors"]:
        print("  에러 예시:")
        for e in r["errors"]:
            print(f"    - {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
