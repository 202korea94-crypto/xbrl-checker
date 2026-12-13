"""U1: 업계 표준 검증기 Arelle 의 'XBRL 표준 검증 + 계산 링크베이스 검증'을 공시 하나에 돌려 결과를 JSON 으로.
우리 규칙이 '기존 검증 위에 무엇을 더 잡나'를 비교하기 위한 기준 (scripts/compare_validation.py 에서 씀).

    python -m scripts.arelle_validate data/raw/x.zip out.json

Arelle 은 한 프로세스에 세션 하나라 공시마다 따로 실행한다 (build_facts 와 같은 이유).
"""

from __future__ import annotations

import json
import sys
import zipfile
from collections import Counter
from pathlib import Path


def validate(zip_path: Path, cache_dir: Path) -> dict:
    from arelle.api.Session import Session
    from arelle.RuntimeOptions import RuntimeOptions
    with zipfile.ZipFile(zip_path) as z:
        instance = next(n for n in z.namelist() if n.endswith(".xbrl"))
    options = RuntimeOptions(entrypointFile=f"{zip_path.resolve()}/{instance}", cacheDirectory=str(cache_dir),
                             internetConnectivity="online", labelLang="ko", validate=True, calcs="c11r")
    with Session() as session:
        session.run(options, logFileName="logToStructuredMessage")
        msgs = session.get_log_messages()
    keep = [m for m in msgs if m.get("levelname") in ("ERROR", "WARNING", "INCONSISTENCY")]
    calc = [m for m in keep if "calc" in str(m.get("messageCode", "")).lower()]
    return {"zip": zip_path.name, "codes": Counter(str(m.get("messageCode")) for m in keep),
            # 메시지를 자르지 않는다: 계정·Context 는 메시지 끝에 있어서, 400자로 자르던 첫 버전은 긴 경보를 집계에서 빠뜨렸다 (E21)
            "calc": [{"code": m.get("messageCode"), "msg": str(m.get("msg", ""))} for m in calc]}


if __name__ == "__main__":
    out = validate(Path(sys.argv[1]), Path(".arelle_cache"))
    Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(out["zip"], dict(out["codes"]), "계산 불일치", len(out["calc"]))
