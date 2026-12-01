"""
scripts/compare_arelle.py — Arelle 표준 계산 검증(Calculations 1.1) 결과를 우리 엔진 결과와 한 건씩 대조 [2-7]

사용 (인터넷 필요: Arelle 이 택소노미를 씀):
  python -m scripts.compare_arelle                     # data/raw/ 의 첫 번째 zip

Arelle 불일치 한 건을 이렇게 분류한다 (Arelle 메시지의 구조화된 정보만 사용 — 글자 추측 없음)
  A. 연결/별도 섞임   : 합계 공식이 속한 표(연결/별도)와 숫자의 scope 가 다름 (0-4 발견)
  B. 본문 아닌 숫자   : 숫자에 연결/별도 외의 조건이 더 붙음 (예: 자본변동표 '보고금액') — 본문 공식이 일부만 적용됨 (2-7 발견)
  A+B                 : 둘 다
  C. 검토 필요        : 둘 다 아님 = 진짜 불일치 후보 → 우리 엔진이 같은 숫자를 어떻게 판정했는지 함께 표시

표(role) 번호 규칙: DART 재무제표 표 번호 끝자리 0 = 연결, 5 = 별도 (예: D210000 연결 재무상태표, D210005 별도) — 0-4 에서 확인
"""

from __future__ import annotations

import collections
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from app.settings import ROOT, get_settings

CS_AXIS = "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"
SCOPE_BY_MEMBER = {"ifrs-full:ConsolidatedMember": "연결", "ifrs-full:SeparateMember": "별도"}
ROLE_PATTERN = re.compile(r"role-(D\d{6})")
SUM_PATTERN = re.compile(r"reported sum \[(-?\d+), (-?\d+)\] computed sum \[(-?\d+), (-?\d+)\]")


@dataclass
class ArelleInconsistency:
    concept: str
    role: str
    role_scope: str
    fact_scope: str
    other_dims: list[tuple[str, str]]
    period: str
    reported: int
    computed: int
    category: str = ""


def _props(ref: dict) -> dict:
    return {p[0]: p[1:] for p in ref.get("properties", [])}


def parse(message: dict) -> ArelleInconsistency:
    """Arelle 구조화 메시지 한 건 → 분류용 정보. 합계 숫자 = refs[0] (Arelle 이 첫 번째로 붙임)."""
    role = ROLE_PATTERN.search(message["msg"]).group(1)
    rl, rh, cl, ch = map(int, SUM_PATTERN.search(message["msg"]).groups())
    total = _props(message["refs"][0])
    context = total["contextRef"]                        # [context id, [[entity…], [instant|startDate…], [dimensions, n, [[축, 값]…]]]]
    details = {d[0]: d[1:] for d in context[1]}
    dims = [tuple(x) for x in details.get("dimensions", [None, []])[1]]
    period = details["instant"][0] if "instant" in details else f"{details['startDate'][0]}~{details['endDate'][0]}"
    scope = next((SCOPE_BY_MEMBER.get(m, "?") for a, m in dims if a == CS_AXIS), "-")
    return ArelleInconsistency(concept=total["QName"][0], role=role, role_scope="별도" if role.endswith("5") else "연결",
                               fact_scope=scope, other_dims=[d for d in dims if d[0] != CS_AXIS], period=period,
                               reported=(rl + rh) // 2, computed=(cl + ch) // 2)


def classify(x: ArelleInconsistency) -> str:
    a = x.role_scope != x.fact_scope
    b = bool(x.other_dims)
    return "A+B" if a and b else "A. 연결/별도 섞임" if a else "B. 본문 아닌 숫자" if b else "C. 검토 필요"


def run_arelle(zip_path: Path) -> list[dict]:
    from arelle.api.Session import Session
    from arelle.RuntimeOptions import RuntimeOptions
    import zipfile

    with zipfile.ZipFile(zip_path) as z:
        instance = next(n for n in z.namelist() if n.endswith(".xbrl"))
    options = RuntimeOptions(entrypointFile=f"{zip_path.resolve()}/{instance}", validate=True, calcs="c11r",
                             cacheDirectory=str(ROOT / ".arelle_cache"), internetConnectivity="online")
    with Session() as session:
        session.run(options, logFileName="logToStructuredMessage")
        return [m for m in session.get_log_messages() if "calc" in str(m.get("messageCode", "")).lower()]


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    paths = [Path(a) for a in args] or sorted(get_settings().raw_dir.glob("*.zip"))[-1:]
    if not paths:
        print("data/raw/ 에 zip 이 없습니다.")
        return 1
    messages = run_arelle(paths[0])
    items = [parse(m) for m in messages]
    for x in items:
        x.category = classify(x)
    print(f"== Arelle 계산 불일치 {len(items)}건 ({paths[0].name}, Calculations 1.1 반올림 기준)")
    for cat, n in sorted(collections.Counter(x.category for x in items).items()):
        print(f"  {cat}: {n}건")
    print("  [건별] 표 / 공식의 scope ← 숫자의 scope / 추가 조건 / 기간 / 보고 vs 계산 (백만 원)")
    for x in sorted(items, key=lambda i: (i.category, i.role, i.period)):
        extra = ",".join(m.split(":")[1] for _, m in x.other_dims) or "-"
        code = x.category.split(".")[0]                 # "A+B" / "A" / "B" / "C"
        print(f"  [{code:3}] {x.role} {x.role_scope}←{x.fact_scope} {x.concept.split(':')[1]:28} {extra:22} "
              f"{x.period:23} {x.reported / 1e6:>14,.0f} vs {x.computed / 1e6:>14,.0f}")
    real = [x for x in items if x.category.startswith("C")]
    print(f"  → 진짜 불일치 후보(C): {len(real)}건" + (" — 공시 확인 필요" if real else " — Arelle 불일치는 모두 설명됨"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
