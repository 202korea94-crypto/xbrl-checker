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

숫자 찾기 원칙
  - scope 가 같아야 한다 (연결 식엔 연결 숫자만 — 0-4 오탐의 교훈)
  - 조건(other_dims)이 규칙에 적힌 것과 '정확히' 같아야 한다 (본문 항은 조건 없음)
  - 단위는 합계와 같아야 한다
  - 같은 기말에 기간이 다른 숫자가 여럿이면(예: 1년치·3개월치) 합계와 시작일이 같은 것을 고른다
  - 그래도 값이 다른 후보가 여럿이면 → 판단 불가 (임의로 고르지 않는다)
"""

from __future__ import annotations

from datetime import date, datetime

from app.engine.results import CheckResult, Evidence, Report
from app.engine.tolerance import compare
from app.models import Fact, FactSet
from app.rules.loader import Catalog
from app.rules.schema import Equation, Rule, Term

ENGINE_VERSION = "0.1.0"


def _prior_year_end(d: date) -> date:
    return d.replace(year=d.year - 1)


def find_one(facts: list[Fact], term: Term, scope: str, end: date, like: Fact) -> tuple[Fact | None, str]:
    """항(term) 하나에 맞는 숫자를 하나로 정한다. (숫자, '') 또는 (None, 못 찾은 이유)."""
    target_end = _prior_year_end(end) if term.period == "prior" else end
    cands = [f for f in facts
             if f.concept == term.concept and f.scope == scope and f.other_dims == term.dims_key
             and f.period.end == target_end and f.unit == like.unit]
    if not cands:
        return None, f"{term} ({scope} {target_end}) 숫자 없음"
    if like.period.kind == "duration" and term.period == "current":
        same_start = [f for f in cands if f.period.kind == "duration" and f.period.start == like.period.start]
        cands = same_start or cands
    if len({f.value for f in cands}) > 1:
        values = ", ".join(f"{f.value:,}({f.period})" for f in cands[:4])
        return None, f"{term} ({scope} {target_end}) 후보가 여럿이고 값이 다름: {values}"
    return cands[0], ""


def _evidence(role: str, term: Term, f: Fact, rcept_no: str = "") -> Evidence:
    return Evidence(role=role, term=str(term), concept=f.concept, label=f.label, weight=term.weight,
                    value=f.value, decimals=f.decimals, period=str(f.period), context_id=f.context_id,
                    rcept_no=rcept_no)


def check_equation(rule: Rule, eq: Equation, facts: list[Fact]) -> list[CheckResult]:
    results = []
    for scope in eq.scopes:
        totals = [f for f in facts if f.concept == eq.total.concept and f.scope == scope
                  and f.other_dims == eq.total.dims_key]
        for total in sorted(totals, key=lambda f: f.period.end, reverse=True):
            base = dict(rule_id=rule.id, rule_name=rule.name, severity=rule.severity, equation=str(eq),
                        note=eq.note, scope=scope, period_end=total.period.end)
            parts, problems = [], []
            for term in eq.parts:
                f, why = find_one(facts, term, scope, total.period.end, total)
                if f is None:
                    problems.append(why)
                else:
                    parts.append((term, f))
            evidence = [_evidence("합계", eq.total, total)] + [_evidence("구성요소", t, f) for t, f in parts]
            if problems:
                results.append(CheckResult(**base, status="판단 불가", evidence=evidence, reason="; ".join(problems)))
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


def check_continuity(rule: Rule, current: FactSet, prior: FactSet) -> list[CheckResult]:
    """X05: 두 공시에 함께 들어 있는 같은 기간 숫자가 같은지.
    예) 2025 공시의 2024년 말 자산 = 2024 공시의 2024년 말 자산 / 2023년 말끼리도 (겹치는 기간 전부)."""
    results = []
    for concept in rule.concepts:
        prior_by_key: dict[tuple, list[Fact]] = {}
        for f in prior.facts:
            if f.concept == concept and f.is_statement_body and f.scope in rule.scopes:
                prior_by_key.setdefault(_body_key(f), []).append(f)
        # 이번 공시에서 '전기 공시의 회계연도 말 이하'인 기간만 = 두 공시가 겹칠 수 있는 기간
        overlap_end = date(prior.filing.fiscal_year, 12, 31)
        mine = [f for f in current.facts if f.concept == concept and f.is_statement_body
                and f.scope in rule.scopes and f.period.end <= overlap_end]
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
            reason = "" if c.consistent else (
                f"{prior.filing.fiscal_year} 공시와 {c.difference:,} 다름 — 재작성(오류수정·회계정책 변경)이면 "
                f"주석 설명 확인, 아니면 입력 실수 의심")
            results.append(CheckResult(**base, status="일치" if c.consistent else "불일치",
                                       actual=c.actual, expected=c.expected, difference=c.difference,
                                       tolerance=c.tolerance, excess=c.excess, reason=reason,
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
                results.extend(check_equation(rule, eq, factset.facts))
        elif rule.kind == "continuity":
            if prior is None:
                skipped[rule.id] = (f"전기({factset.filing.fiscal_year - 1}) 공시 없음 — "
                                    f"python -m scripts.fetch {factset.filing.corp_name} --year {factset.filing.fiscal_year - 1} → scripts.build_facts")
            else:
                results.extend(check_continuity(rule, factset, prior))
        elif rule.kind == "sign":
            results.extend(check_sign(rule, factset.facts))
        else:
            skipped[rule.id] = "미구현"
    return Report(filing=factset.filing, prior_filing=prior.filing if prior else None,
                  catalog_version=catalog.version, engine_version=ENGINE_VERSION,
                  created_at=datetime.now().isoformat(timespec="seconds"), results=results, skipped_rules=skipped)
