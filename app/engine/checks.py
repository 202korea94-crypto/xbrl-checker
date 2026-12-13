"""
app/engine/checks.py — 규칙을 숫자에 적용한다 [③ 검사 층, 2-3]

equation 규칙 하나의 실행 순서
  1. 식의 scope(연결/별도)마다
  2. 왼쪽(합계) 항에 맞는 숫자를 모두 찾는다 → 그 숫자들의 기말마다 한 번씩 검사 (공시엔 보통 당기·전기·전전기)
  3. 오른쪽 항마다 같은 scope·같은 조건·해당 기말(또는 1년 전 기말)의 숫자를 찾는다
  4. 하나라도 없거나 하나로 정해지지 않으면 → '판단 불가' + 이유
  5. 다 있으면 tolerance.compare() → 일치 / 불일치

continuity 규칙(X05, 2-5): 두 공시에 함께 있는 같은 기간·같은 scope 의 본문 숫자끼리 비교 (check_continuity)
sign 규칙(X06, 2-6): 음수가 될 수 없는 계정의 본문 숫자가 음수인지 (check_sign)
magnitude 규칙(X07, 3-1c): 원화 금액이 자산총계의 factor 배를 넘는지 (check_magnitude) — 주석 포함 모든 원화 칸
range 규칙(X08, 3-1c): 지분율처럼 범위가 정해진 계정이 범위 밖인지 (check_range) — 주석 포함
decimals 규칙(X10, 3-1e): 금액이 밝힌 반올림 자리와 값이 모순되는지 (check_decimals) — 주석 포함
nonnegative 규칙(X11, 3-2b): 음수 금지 계정(DQC 0080)이 음수인지 (check_nonnegative) — 주석 포함, 차감 계정 조건 제외

숫자 찾기 원칙
  - scope 가 같아야 한다 (연결 식엔 연결 숫자만 — 0-4 오탐의 교훈)
  - 조건(other_dims)이 규칙에 적힌 것과 '정확히' 같아야 한다 (본문 항은 조건 없음)
  - 단위는 합계와 같아야 한다
  - 기간(duration) 숫자는 시작일·종료일이 모두 맞아야 한다 [0.3.0]
      합계가 기간이면 합계와 같은 기간(전기 항은 1년 앞당긴 기간), 합계가 시점이면 그 시점에 끝나는 1년(12개월).
      같은 기간이 없으면 다른 기간(예: 4분기 3개월치)으로 대신하지 않고 → 판단 불가
      (0.2.x 는 같은 시작일이 없으면 다른 기간 후보를 그대로 썼다 — 연간 합계와 분기 구성요소가 '일치'로 나온 버그)
  - 그래도 값이 다른 후보가 여럿이면 → 판단 불가 (임의로 고르지 않는다)
  - 구성요소는 있는데 합계가 없으면(당기말·전기말) → 판단 불가 '합계 누락' [0.3.0] (예전엔 결과가 0건이라 조용히 사라졌다)
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from app.engine.results import CheckResult, Evidence, Report
from app.engine.tolerance import compare
from app.models import Fact, FactSet
from app.rules.loader import Catalog
from app.rules.schema import Equation, Rule, Term

ENGINE_VERSION = "0.4.1"


def _year_earlier(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:                      # 2월 29일
        return d.replace(year=d.year - 1, day=28)


def _months_back(d: date, n: int) -> date:
    m = d.year * 12 + (d.month - 1) - n
    return d.replace(year=m // 12, month=m % 12 + 1, day=1) if d.day == 1 else _year_earlier(d)


def _months(start: date, end: date) -> int:
    return (end.year * 12 + end.month) - (start.year * 12 + start.month) + 1


# 공시가 보여 주는 기말을 정하는 재무상태표 계정들 — 하나만(자산총계) 보면 그 칸이 빠진 해가 통째로 사라진다 [0.4.0]
ANCHORS = {"ifrs-full:Assets", "ifrs-full:Liabilities", "ifrs-full:Equity", "ifrs-full:EquityAndLiabilities",
           "ifrs-full:CashAndCashEquivalents"}


def balance_sheet_ends(facts: list[Fact], scope: str | None = None) -> set[date]:
    return {f.period.end for f in facts if f.concept in ANCHORS and f.is_statement_body
            and f.period.kind == "instant" and (scope is None or f.scope == scope)}


class Calendar:
    """공시가 보여 주는 기말들로 '직전 기말'을 정한다 [0.3.1].
    전기를 '1년 전'으로 고정하면 6개월 결산 회사(리츠 등)에서 오탐이 난다 (E11: 이리츠코크렙 X04).
    기말 = 재무상태표 주요 계정(ANCHORS) 중 하나라도 있는 날 + 공시의 당기말·전기말(extra) [0.4.0].
    (0.3.1~0.3.2 는 자산총계만 봐서, 당기 자산총계가 빠지면 당기 검사가 통째로 사라졌다 — 사용자 검토)
    아무것도 없으면 12월 결산으로 보고 1년 전."""

    def __init__(self, facts: list[Fact], scope: str, extra: set[date] | None = None):
        self.data_ends = sorted(balance_sheet_ends(facts, scope))      # 실제 숫자가 있는 기말 (간격 추정용)
        self.ends = sorted(set(self.data_ends) | (extra or set()))

    def prev_end(self, end: date) -> date | None:
        """end 바로 앞 기말. 공시에 더 이른 기말이 없으면 None (공시가 보여 주는 범위 밖)."""
        if not self.ends:
            return _year_earlier(end)
        earlier = [e for e in self.ends if e < end]
        return earlier[-1] if earlier else None

    def earliest(self) -> date | None:
        return self.ends[0] if self.ends else None

    def fallback_start(self, end: date) -> date:
        """직전 기말이 없는 가장 이른 열의 기간 시작일 — 기말 간격(보통 12개월, 리츠는 6개월)으로 추정.
        E12: 이리츠코크렙 2023-12-31 열은 앞 기말이 공시에 없어 12개월로 보다가 판단 불가."""
        months = 12
        if len(self.data_ends) >= 2:
            a, b = self.data_ends[-2], self.data_ends[-1]
            months = (b.year * 12 + b.month) - (a.year * 12 + a.month) or 12
        nxt = end + timedelta(days=1)
        return _months_back(nxt, months) if nxt.day == 1 else _year_earlier(end) + timedelta(days=1)


OUT_OF_RANGE = "범위 밖"
# 숫자를 못 정한 이유의 종류 [0.4.0] — 대체식은 '없음'일 때만 시도한다.
# 값이 충돌하거나 기간이 다른데 그 숫자를 빼는 식으로 넘어가면 '거짓 일치'가 된다
# (사용자 검토: 환율효과 5·6 이 함께 있으니 환율효과를 뺀 대체식으로 넘어가 일치)
ABSENT, CONFLICT, OTHER_PERIOD, OTHER_UNIT = "없음", "값 충돌", "기간 다름", "단위 다름"


def target_period(like: Fact, term: Term, cal: Calendar) -> tuple[date | None, date | None]:
    """이 항이 가리키는 (시작일, 종료일). 시작일은 그 항이 기간(duration) 숫자일 때만 쓴다.
    - 당기 항: 합계가 기간이면 합계와 같은 기간, 합계가 시점이면 직전 기말 다음 날 ~ 그 기말
    - 전기 항: 합계가 기간이면 바로 앞의 같은 길이 기간, 합계가 시점이면 직전 기말
    종료일 None = 공시가 보여 주지 않는 기간 (범위 밖)."""
    p = like.period
    if term.period == "current":
        if p.kind == "duration":
            return p.start, p.end
        prev = cal.prev_end(p.end)
        return (prev + timedelta(days=1) if prev else cal.fallback_start(p.end)), p.end
    if p.kind == "duration":
        end = p.start - timedelta(days=1)
        return _months_back(p.start, _months(p.start, p.end)), end
    prev = cal.prev_end(p.end)
    return (None, None) if prev is None else (_year_earlier(prev) + timedelta(days=1), prev)


def find_term(facts: list[Fact], term: Term, scope: str, end: date, like: Fact,
              cal: Calendar | None = None) -> tuple[Fact | None, str, str]:
    """항(term) 하나에 맞는 숫자를 하나로 정한다. (숫자, '', '') 또는 (None, 못 찾은 이유, 이유 종류).
    종류: ABSENT(숫자 없음) / CONFLICT(후보 값이 다름) / OTHER_PERIOD(다른 기간만 있음) / OUT_OF_RANGE(공시에 없는 기간)."""
    cal = cal or Calendar(facts, scope)
    start, target_end = target_period(like, term, cal)
    if target_end is None or (term.period == "prior" and cal.earliest() and target_end < cal.earliest()):
        return None, f"{OUT_OF_RANGE}: {term} ({scope}) 의 기간이 공시에 없음", OUT_OF_RANGE
    any_unit = [f for f in facts
                if f.concept == term.concept and f.scope == scope and f.other_dims == term.dims_key
                and f.period.end == target_end]
    cands = [f for f in any_unit if f.unit == like.unit]
    if not any_unit:
        return None, f"{term} ({scope} {target_end}) 숫자 없음", ABSENT
    if not cands:
        # 그 행은 있는데 단위(통화)가 다름 — '행 없음'으로 보고 대체식으로 넘어가면 거짓 일치 (E14: 환율효과를 USD 로)
        units = ", ".join(sorted({f.unit for f in any_unit}))
        return None, f"{term} ({scope} {target_end}) 단위가 다름: {units} (합계는 {like.unit})", OTHER_UNIT
    # 기간 숫자는 시작일까지 맞아야 같은 기간이다 — 다른 기간으로 대신 맞추지 않는다 [0.3.0]
    same = [f for f in cands if f.period.kind == "instant" or f.period.start == start]
    if not same:
        others = ", ".join(sorted({str(f.period) for f in cands})[:4])
        return None, (f"{term} ({scope}) 같은 기간({start}~{target_end}) 숫자 없음 — "
                      f"다른 기간 숫자만 있음: {others} (기간이 다르면 대사하지 않음)"), OTHER_PERIOD
    cands = same
    if len({f.value for f in cands}) > 1:
        values = ", ".join(f"{f.value:,}({f.period})" for f in cands[:4])
        return None, f"{term} ({scope} {target_end}) 후보가 여럿이고 값이 다름: {values}", CONFLICT
    return cands[0], "", ""


def find_one(facts: list[Fact], term: Term, scope: str, end: date, like: Fact,
             cal: Calendar | None = None) -> tuple[Fact | None, str]:
    """find_term 의 짧은 형태 (이유 종류 없이)."""
    f, why, _ = find_term(facts, term, scope, end, like, cal)
    return f, why


def _evidence(role: str, term: Term, f: Fact, rcept_no: str = "") -> Evidence:
    return Evidence(role=role, term=str(term), concept=f.concept, label=f.label, weight=term.weight,
                    value=f.value, decimals=f.decimals, period=str(f.period), context_id=f.context_id,
                    rcept_no=rcept_no, unit=f.unit)


def missing_totals(rule: Rule, eq: Equation, facts: list[Fact], scope: str, ends: set[date],
                   have: set[date]) -> list[CheckResult]:
    """구성요소(당기 항)는 있는데 합계가 없는 기말 → 판단 불가 '합계 누락'.
    ends 는 사업보고서가 반드시 보여 주는 기말(당기말·전기말)만 — 3년치 재무상태표 같은 추가 열에서 헛경보가 나지 않게."""
    out = []
    for end in sorted(ends - have, reverse=True):
        terms = list({str(t): t for g in [eq.parts, *eq.alt_parts] for t in g}.values())
        found = [(t, f) for t in terms if t.period == "current"
                 for f in facts if f.concept == t.concept and f.scope == scope
                 and f.other_dims == t.dims_key and f.period.end == end]
        if not found:
            continue                        # 식의 숫자가 하나도 없음 → 이 기말엔 해당 없음
        out.append(CheckResult(
            rule_id=rule.id, rule_name=rule.name, severity=rule.severity, equation=str(eq), note=eq.note,
            scope=scope, period_end=end, status="판단 불가",
            evidence=[_evidence("구성요소", t, f) for t, f in found],
            reason=f"합계 누락: {eq.total} ({scope} {end}) 숫자가 없어 대사 불가 — 구성요소는 있음 "
                   f"({', '.join(sorted({t.concept.split(':')[1] for t, _ in found}))}). "
                   + ("자본변동표의 그 열(조건)이 없거나 다른 멤버로 태깅됐는지 확인" if eq.total.dims
                      else "합계 태그가 빠졌거나 다른 계정으로 태깅됐는지 확인")))
    return out


def check_equation(rule: Rule, eq: Equation, facts: list[Fact], ends: set[date] | None = None) -> list[CheckResult]:
    """ends: 합계 누락을 확인할 기말들 (run 이 당기말·전기말을 넘긴다. None 이면 확인 안 함 — 민감도 재검사용)."""
    results = []
    for scope in eq.scopes:
        totals = [f for f in facts if f.concept == eq.total.concept and f.scope == scope
                  and f.other_dims == eq.total.dims_key]
        if ends:
            results.extend(missing_totals(rule, eq, facts, scope, ends, {f.period.end for f in totals}))
        cal = Calendar(facts, scope, ends)
        groups = [eq.parts, *eq.alt_parts]
        for total in sorted(totals, key=lambda f: f.period.end, reverse=True):
            # 구성요소 묶음을 순서대로 시도 — 처음으로 숫자를 다 찾은 묶음을 쓴다 (대체식, 0.3.1).
            # 단, 다음 묶음으로 넘어가는 건 숫자가 '없어서' 실패했을 때만 [0.4.0]. 값 충돌·다른 기간이면 거기서 판단 불가.
            tries, stop = [], None
            for group in groups:
                parts, problems, kinds = [], [], set()
                for term in group:
                    f, why, kind = find_term(facts, term, scope, total.period.end, total, cal)
                    if f is None:
                        problems.append(why)
                        kinds.add(kind)
                    else:
                        parts.append((term, f))
                tries.append((group, parts, problems))
                if not problems:
                    break
                if kinds - {ABSENT, OUT_OF_RANGE}:
                    stop = tries[-1]            # 충돌·기간 다름 — 대체식으로 피해 가지 않는다
                    break
            if not tries[-1][2]:
                group, parts, problems = tries[-1]
            elif stop is not None:
                group, parts, problems = stop
                if len(tries) > 1:
                    problems = problems + ["(숫자가 충돌하거나 기간이 달라 대체식으로 넘어가지 않음)"]
                tries = [stop]
            else:
                group, parts, problems = tries[0]
            if problems and all(p.startswith(OUT_OF_RANGE) for p in problems):
                continue                        # 공시가 보여 주지 않는 기간(전전기 등)이 필요 → 해당 없음
            used_alt = group is not eq.parts
            base = dict(rule_id=rule.id, rule_name=rule.name, severity=rule.severity, equation=eq.formula(group),
                        note=(eq.note + " (대체식)" if used_alt else eq.note), scope=scope, period_end=total.period.end)
            evidence = [_evidence("합계", eq.total, total)] + [_evidence("구성요소", t, f) for t, f in parts]
            if problems:
                tried = ("" if len(tries) == 1 else
                         " | 대체식도 안 됨: " + " / ".join("; ".join(t[2]) for t in tries[1:]))
                results.append(CheckResult(**base, status="판단 불가", evidence=evidence,
                                           reason="; ".join(problems) + tried))
                continue
            c = compare(total, [(f, t.weight) for t, f in parts])
            reason = "" if c.consistent else (
                f"차이 {c.difference:,} 이 허용오차 {c.tolerance:,} (반올림 범위)를 {c.excess:,} 넘음")
            results.append(CheckResult(**base, status="일치" if c.consistent else "불일치",
                                       actual=c.actual, expected=c.expected, difference=c.difference,
                                       tolerance=c.tolerance, excess=c.excess, evidence=evidence, reason=reason))
    return results


def _body_key(f: Fact) -> tuple:
    """연속성 비교의 짝 기준: 같은 계정·scope·기간(시작·끝)·단위의 본문 숫자."""
    return (f.concept, f.scope, f.period.kind, f.period.start, f.period.end, f.unit)


def continuity_pattern(mine: Fact, other: Fact, mine_by: dict[str, list[Fact]],
                       prior_by_value: dict[tuple, set[str]]) -> tuple[str, str]:
    """두 공시의 같은 칸이 다를 때 '어떻게' 다른지 (3-1d, E5).
    재작성·재분류로 생기는 정상 차이(기타)와, 태깅 실수의 모양(부호·뒤바뀜·단위)을 나눠 사람이 먼저 볼 것을 고르게 한다."""
    a, b = mine.value, other.value
    if a == -b:
        return "부호 반대", "같은 금액을 두 해 공시에서 반대 부호로 태깅 — 둘 중 한 해는 부호 오류"
    # 행 뒤바뀜: 이번 공시의 이 값이 전기 공시에서는 다른 계정의 값이고, 전기 공시의 이 값이 이번 공시의 다른 계정에 있음
    elsewhere_then = prior_by_value.get((mine.scope, mine.period, mine.unit, a), set()) - {mine.concept}
    elsewhere_now = {f.concept for fs in mine_by.values() for f in fs
                     if f.scope == mine.scope and f.period == mine.period and f.unit == mine.unit
                     and f.value == b} - {mine.concept}   # 단위가 같아야 (원화 ↔ 주식 수는 뒤바뀜 아님, E14)
    # 같은 상대 계정이 양방향에서 확인될 때만 '뒤바뀜' [0.4.0] — 예전엔 한 값은 B, 다른 값은 C 에 있어도 뒤바뀜이라 했다
    # (사용자 검토: 16개사 '행 뒤바뀜' 18건 중 10건은 같은 상대 계정이 없었음)
    swapped = elsewhere_then & elsewhere_now
    if a != 0 and b != 0 and swapped:
        names = ", ".join(sorted(c.split(":")[1] for c in swapped)[:2])
        return "행 뒤바뀜", f"{names} 과(와) 값을 서로 주고받음 (양쪽 공시에서 확인) — 표의 행에 태그를 잘못 붙였는지 확인"
    if a != 0 and b != 0 and (elsewhere_then or elsewhere_now):
        names = ", ".join(sorted(c.split(":")[1] for c in elsewhere_then | elsewhere_now)[:2])
        return "같은 금액 다른 계정", f"같은 금액이 다른 계정({names})에 있음 — 재분류일 수도, 태그를 잘못 붙였을 수도 (서로 바뀐 건 확인 안 됨)"
    if a != 0 and b != 0:
        n = abs(a / b).log10()
        if abs(n - n.to_integral_value()) < Decimal("1e-9") and n.to_integral_value() != 0:
            return "단위", f"{abs(a / b):,.0f}배 차이 — 원·천 원·백만 원 단위 혼동"
        if abs(a - b) <= abs(b) * Decimal("0.001"):
            return "소액", "0.1% 이하 차이 — 반올림·단위 표시(decimals) 차이일 가능성"
    return "기타", "재작성(오류수정·회계정책 변경)·재분류면 주석의 전기 재작성 설명 확인, 아니면 입력 실수 의심"


def check_continuity(rule: Rule, current: FactSet, prior: FactSet) -> list[CheckResult]:
    """X05: 두 공시에 함께 들어 있는 같은 기간 숫자가 같은지.
    예) 2025 공시의 2024년 말 자산 = 2024 공시의 2024년 말 자산 / 2023년 말끼리도 (겹치는 기간 전부)."""
    results = []
    # 계정별로 한 번만 나눠 둔다 (X09 는 본문 전 계정이라, 계정마다 전체를 훑으면 느림)
    overlap_end = date(prior.filing.fiscal_year, 12, 31)      # 두 공시가 겹칠 수 있는 기간의 끝
    mine_by: dict[str, list[Fact]] = {}
    for f in current.facts:
        if f.is_statement_body and f.scope in rule.scopes and f.period.end <= overlap_end:
            mine_by.setdefault(f.concept, []).append(f)
    prior_by_key: dict[tuple, list[Fact]] = {}
    for f in prior.facts:
        if f.is_statement_body and f.scope in rule.scopes:
            prior_by_key.setdefault(_body_key(f), []).append(f)
    # 행 뒤바뀜 판정용: 전기 공시에서 (scope, 기간, 값) → 계정들
    prior_by_value: dict[tuple, set[str]] = {}
    for f in prior.facts:
        if f.is_statement_body and f.scope in rule.scopes and f.value != 0:
            prior_by_value.setdefault((f.scope, f.period, f.unit, f.value), set()).add(f.concept)
    concepts = sorted(mine_by) if rule.all_body else rule.concepts
    for concept in concepts:
        mine = mine_by.get(concept, [])
        for f in sorted(mine, key=lambda x: (x.scope, x.period.end), reverse=True):
            base = dict(rule_id=rule.id, rule_name=rule.name, severity=rule.severity,
                        equation=f"{concept.split(':')[1]} ({current.filing.fiscal_year} 공시) = "
                                 f"{concept.split(':')[1]} ({prior.filing.fiscal_year} 공시)",
                        scope=f.scope, period_end=f.period.end)
            term = Term(concept=concept)
            ev_mine = _evidence("이번 공시", term, f, current.filing.rcept_no)
            cands = prior_by_key.get(_body_key(f), [])
            if not cands:
                results.append(CheckResult(**base, status="판단 불가", evidence=[ev_mine],
                                           reason=f"{prior.filing.fiscal_year} 공시에 같은 기간({f.period}) 숫자 없음"))
                continue
            if len({c.value for c in cands}) > 1:
                results.append(CheckResult(**base, status="판단 불가", evidence=[ev_mine],
                                           reason=f"{prior.filing.fiscal_year} 공시에 같은 기간 후보가 여럿이고 값이 다름"))
                continue
            other = cands[0]
            c = compare(f, [(other, 1)])
            consistent, tol = c.consistent, c.tolerance
            # 두 공시의 반올림 자리가 다르면(예: 한 해는 원 단위, 다음 해는 백만 원) 백만 원 합계는 '반올림된 항목들의 합'이라
            # 원 단위 정확한 값과 반올림 단위의 1~2배까지 차이 날 수 있다 (3-2: GS건설 X05 7건, X09 '소액' 다수)
            if not consistent and f.decimals != other.decimals:
                known = [d for d in (f.decimals, other.decimals) if d is not None]
                if known:
                    tol = c.tolerance + 2 * Decimal(10) ** (-min(known))
                    consistent = abs(c.difference) <= tol
            pattern, reason = "", ""
            if not consistent:
                pattern, why = continuity_pattern(f, other, mine_by, prior_by_value)
                reason = f"{prior.filing.fiscal_year} 공시와 {c.difference:,} 다름 [{pattern}] — {why}"
            results.append(CheckResult(**base, status="일치" if consistent else "불일치", pattern=pattern,
                                       actual=c.actual, expected=c.expected, difference=c.difference,
                                       tolerance=tol, excess=max(abs(c.difference) - tol, Decimal(0)), reason=reason,
                                       evidence=[ev_mine, _evidence("전기 공시", term, other, prior.filing.rcept_no)]))
    return results


def check_sign(rule: Rule, facts: list[Fact]) -> list[CheckResult]:
    """X06: 성격상 음수가 될 수 없는 계정의 본문 숫자가 음수인지. 연결·별도 × 모든 기간."""
    results = []
    for concept in rule.concepts:
        mine = [f for f in facts if f.concept == concept and f.is_statement_body and f.scope in rule.scopes]
        for f in sorted(mine, key=lambda x: (x.scope, x.period.end), reverse=True):
            negative = f.value < 0
            results.append(CheckResult(
                rule_id=rule.id, rule_name=rule.name, severity=rule.severity,
                equation=f"{concept.split(':')[1]} ≥ 0", scope=f.scope, period_end=f.period.end,
                status="불일치" if negative else "일치", actual=f.value,
                evidence=[_evidence("합계", Term(concept=concept), f)],
                reason=f"{f.label or concept} 이 음수({f.value:,}) — 부호를 반대로 입력했는지 확인" if negative else ""))
    return results


def check_magnitude(rule: Rule, facts: list[Fact]) -> list[CheckResult]:
    """X07: 원화 금액이 자산총계(본문, 가장 큰 값)의 factor 배를 넘는 칸. 불일치만 결과로 남긴다
    (원화 칸 수천 개마다 '일치'를 남기면 결과가 묻히므로). 자산총계가 없으면 run() 에서 '실행 안 함'."""
    assets = [f for f in facts if f.concept == "ifrs-full:Assets" and f.is_statement_body and f.unit == "KRW"]
    biggest = max(assets, key=lambda f: f.value)
    limit = biggest.value * rule.factor
    results = []
    for f in facts:
        if f.unit == "KRW" and f.scope in rule.scopes and abs(f.value) > limit:
            results.append(CheckResult(
                rule_id=rule.id, rule_name=rule.name, severity=rule.severity,
                equation=f"|{f.name}| ≤ 자산총계 × {rule.factor}", scope=f.scope, period_end=f.period.end,
                status="불일치", actual=f.value, expected=limit,
                evidence=[_evidence("합계", Term(concept=f.concept), f), _evidence("구성요소", Term(concept=biggest.concept), biggest)],
                reason=f"{f.label or f.concept} {f.value:,}원 = 자산총계의 {abs(f.value) / biggest.value:,.0f}배 — "
                       f"백만·천 원 단위를 원 단위로 입력했거나 외화 금액을 원화로 표시했는지 확인"))
    return results


def check_range(rule: Rule, facts: list[Fact]) -> list[CheckResult]:
    """X08: 범위가 정해진 계정(지분율 0~1 등)의 모든 칸 — 주석 포함, 조건(회사별 행) 상관없이."""
    results = []
    for concept in rule.concepts:
        mine = [f for f in facts if f.concept == concept and f.scope in rule.scopes]
        for f in sorted(mine, key=lambda x: (x.scope, x.period.end, x.context_id), reverse=True):
            bad = not (rule.min_value <= f.value <= rule.max_value)
            results.append(CheckResult(
                rule_id=rule.id, rule_name=rule.name, severity=rule.severity,
                equation=f"{rule.min_value} ≤ {concept.split(':')[1]} ≤ {rule.max_value} [{f.context_id}]",
                scope=f.scope, period_end=f.period.end, status="불일치" if bad else "일치", actual=f.value,
                evidence=[_evidence("합계", Term(concept=concept), f)],
                reason=(f"{f.label or concept} {f.value} 이 범위 밖 — 퍼센트(52)를 비율(0.52)로 바꾸지 않고 입력했는지 확인"
                        if bad else "")))
    return results


def is_currency(unit: str) -> bool:
    """통화 단위인가 (KRW, USD, EUR … ISO 3글자). 주식 수·비율·주당이익은 제외."""
    return len(unit) == 3 and unit.isalpha() and unit.isupper()


def check_decimals(rule: Rule, facts: list[Fact]) -> list[CheckResult]:
    """X10: decimals 가 -6(백만 원 단위로 반올림했다)인데 값이 692,595원처럼 백만 원으로 떨어지지 않으면 모순.
    둘 중 하나는 틀림 — 반올림 자리 표시(decimals)를 잘못 붙였거나, 단위를 바꾸지 않고 값을 넣었거나.
    불일치만 남긴다 (X07 과 같은 이유). 근거: E3 GS건설 자기주식·자본금 12칸이 정정에서 -6 → 0 으로 고쳐짐."""
    results = []
    for f in facts:
        if f.decimals is None or f.decimals > 0 or not is_currency(f.unit) or f.scope not in rule.scopes:
            continue
        step = Decimal(10) ** (-f.decimals)
        if f.value % step != 0:
            results.append(CheckResult(
                rule_id=rule.id, rule_name=rule.name, severity=rule.severity,
                equation=f"{f.name} [{f.context_id}] 는 {step:,} 단위로 떨어져야 함 (decimals {f.decimals})",
                scope=f.scope, period_end=f.period.end, status="불일치", actual=f.value,
                evidence=[_evidence("합계", Term(concept=f.concept), f)],
                reason=f"{f.label or f.concept} {f.value:,} {f.unit} 인데 반올림 자리는 {step:,} — "
                       f"decimals 를 잘못 붙였거나(정확한 값이면 0) 단위를 바꾸지 않고 입력했는지 확인"))
    return results


def check_nonnegative(rule: Rule, facts: list[Fact]) -> list[CheckResult]:
    """X11: XBRL 은 비용·유출·감소도 양수로 넣고, 괄호는 표시 설정(음수 라벨)으로 붙인다 (E6 에서 사람이 확인한 원칙).
    그래서 목록의 계정이 음수면 부호를 숫자에 넣은 것. 단, 감가상각누계액·평가충당금처럼 원래 빼는 조건이 붙은 칸은
    음수가 정상일 수 있어 제외한다 (DQC 0080 의 제외 규칙을 한국 공시 구성원 이름에 맞게 넓힘). 불일치만 남긴다."""
    wanted, words = set(rule.concepts), [w.lower() for w in rule.exclude_member_words]
    results = []
    for f in facts:
        if f.concept not in wanted or f.value >= 0 or f.scope not in rule.scopes:
            continue
        dim_text = " ".join(a + " " + m for a, m in f.other_dims).lower()
        if any(w in dim_text for w in words):
            continue
        results.append(CheckResult(
            rule_id=rule.id, rule_name=rule.name, severity=rule.severity,
            equation=f"{f.name} ≥ 0 [{f.context_id}]", scope=f.scope, period_end=f.period.end,
            status="불일치", actual=f.value, evidence=[_evidence("합계", Term(concept=f.concept), f)],
            reason=f"{f.label or f.concept} 이 음수({f.value:,}) — XBRL 은 비용·유출·감소도 양수로 넣고 괄호는 표시 설정으로 붙임. "
                   f"숫자에 부호를 넣었는지 확인"))
    return results


def report_ends(factset: FactSet) -> set[date]:
    """사업보고서가 반드시 보여 주는 기말: 당기말·전기말.
    당기말은 공시 자체(사업연도 12월 말)로 정한다 — 숫자가 있는 날짜로 고르면 빠진 칸이 있는 해가 사라짐 [0.4.0].
    전기말은 재무상태표 주요 계정이 있는 날 중 당기말 바로 앞 (6개월 결산도 맞게), 없으면 1년 전."""
    cur = date(factset.filing.fiscal_year, 12, 31)
    earlier = sorted(e for e in balance_sheet_ends(factset.facts) if e < cur)
    return {cur, earlier[-1] if earlier else _year_earlier(cur)}


def run(catalog: Catalog, factset: FactSet, prior: FactSet | None = None) -> Report:
    """규칙 목록 전체를 공시 하나에 적용 (prior = 전년도 공시, X05 용).
    실행하지 못한 규칙은 '실행 안 함'으로 이유와 함께 기록 (조용히 빠지지 않게)."""
    if prior is not None:
        same_corp = prior.filing.corp_code == factset.filing.corp_code
        if not same_corp or prior.filing.fiscal_year != factset.filing.fiscal_year - 1:
            raise ValueError(f"전기 공시가 맞지 않습니다: {prior.filing.corp_name} {prior.filing.fiscal_year} "
                             f"(필요: {factset.filing.corp_name} {factset.filing.fiscal_year - 1})")
    results, skipped = [], {}
    for rule in catalog.rules:
        if rule.kind == "equation":
            for eq in rule.equations:
                results.extend(check_equation(rule, eq, factset.facts, ends=report_ends(factset)))
        elif rule.kind == "continuity":
            if prior is None:
                skipped[rule.id] = (f"전기({factset.filing.fiscal_year - 1}) 공시 없음 — "
                                    f"python -m scripts.fetch {factset.filing.corp_name} --year {factset.filing.fiscal_year - 1} → scripts.build_facts")
            else:
                results.extend(check_continuity(rule, factset, prior))
        elif rule.kind == "sign":
            results.extend(check_sign(rule, factset.facts))
        elif rule.kind == "magnitude":
            if any(f.concept == "ifrs-full:Assets" and f.is_statement_body and f.unit == "KRW" and f.value > 0
                   for f in factset.facts):
                results.extend(check_magnitude(rule, factset.facts))
            else:                               # 0 이하면 기준이 될 수 없음 (0으로 나누기로 검사 전체가 멈춤, 사용자 검토)
                skipped[rule.id] = "본문 자산총계(원화)가 없거나 0 이하라 기준을 정할 수 없음"
        elif rule.kind == "range":
            results.extend(check_range(rule, factset.facts))
        elif rule.kind == "decimals":
            results.extend(check_decimals(rule, factset.facts))
        elif rule.kind == "nonnegative":
            results.extend(check_nonnegative(rule, factset.facts))
        else:
            skipped[rule.id] = "미구현"
    return Report(filing=factset.filing, prior_filing=prior.filing if prior else None,
                  catalog_version=catalog.version, engine_version=ENGINE_VERSION,
                  created_at=datetime.now().isoformat(timespec="seconds"), results=results, skipped_rules=skipped)
