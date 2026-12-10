"""
app/engine/sensitivity.py — '살아 있는 검사'인지 확인 (민감도 검사) [③ 검사 층, 2-4]

생각
  어떤 검사가 '일치'라고 나왔을 때, 그 검사가 정말 숫자를 확인한 건지 알 수 없다.
  엉뚱한 숫자끼리 우연히 맞았거나, 같은 숫자를 자기 자신과 비교했을 수도 있다.

  그래서 일치한 결과마다 근거 숫자를 하나씩 일부러 크게 바꿔서(허용오차의 10배 + 1원) 그 식만 다시 돌린다.
    → 불일치로 바뀌면: 그 숫자는 검사에 실제로 영향을 준다 = 살아 있음
    → 그대로 일치면: 그 숫자를 바꿔도 결과가 안 변한다 = 죽은 검사 (규칙이나 숫자 찾기에 문제)

  오류를 심어 정답지와 비교하는 3단계(측정)의 작은 예행연습이기도 하다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.engine.checks import check_continuity, check_equation, check_range, check_sign
from app.engine.results import CheckResult, Report
from app.models import FactSet
from app.rules.loader import Catalog


@dataclass
class SensitivityReport:
    results_checked: int = 0
    perturbations: int = 0
    caught: int = 0
    dead: list[str] = field(default_factory=list)       # 바꿔도 결과가 안 변한 경우 (설명)

    @property
    def all_live(self) -> bool:
        return self.perturbations > 0 and not self.dead


def _same_check(a: CheckResult, b: CheckResult) -> bool:
    return (a.rule_id, a.equation, a.scope, a.period_end) == (b.rule_id, b.equation, b.scope, b.period_end)


def _bump(factset: FactSet, ev, delta, flip_sign: bool = False) -> FactSet:
    """근거 숫자 하나만 바꾼 복사본 (원본 Fact 는 frozen). flip_sign: 부호 검사용으로 음수로 만든다."""
    target = next(f for f in factset.facts
                  if f.context_id == ev.context_id and f.concept == ev.concept and f.value == ev.value)
    new_value = -(abs(target.value) + 1) if flip_sign else target.value + delta
    changed = target.model_copy(update={"value": new_value})
    return factset.model_copy(update={"facts": [changed if f is target else f for f in factset.facts]})


def check_liveness(catalog: Catalog, factset: FactSet, report: Report, prior: FactSet | None = None) -> SensitivityReport:
    out = SensitivityReport()
    for result in report.results:
        if result.status != "일치":
            continue
        rule = catalog.get(result.rule_id)
        out.results_checked += 1
        delta = (result.tolerance or 0) * 10 + 1      # range(X08) 는 허용오차가 없어 +1 → 0~1 범위를 벗어남
        for ev in result.evidence:
            out.perturbations += 1
            if rule.kind == "sign":                 # 부호 검사는 값을 음수로 뒤집어 본다
                rerun = check_sign(rule, _bump(factset, ev, delta, flip_sign=True).facts)
            elif rule.kind == "range":
                rerun = check_range(rule, _bump(factset, ev, delta).facts)
            elif rule.kind == "equation":
                # 결과의 식은 원래 식이거나 대체식(alt_parts) — 어느 쪽이든 그 식이 속한 Equation 을 찾는다 (0.3.1)
                eq = next(e for e in rule.equations
                          if result.equation in {e.formula(g) for g in [e.parts, *e.alt_parts]})
                rerun = check_equation(rule, eq, _bump(factset, ev, delta).facts)
            else:                                   # continuity: 바뀐 숫자가 속한 공시만 바꿔 다시 비교
                cur = _bump(factset, ev, delta) if ev.role == "이번 공시" else factset
                old = _bump(prior, ev, delta) if ev.role == "전기 공시" else prior
                # 바뀐 계정 하나만 다시 비교 (X09 는 본문 전 계정이라 전부 다시 돌리면 느림)
                one = rule.model_copy(update={"concepts": [ev.concept], "all_body": False})
                rerun = check_continuity(one, cur, old)
            again = next((r for r in rerun if _same_check(r, result)), None)
            if again is not None and again.status == "불일치":
                out.caught += 1
            else:
                out.dead.append(f"{result.rule_id} {result.scope} {result.period_end} {result.equation}: "
                                f"{ev.role} {ev.term} 를 {delta:,} 바꿔도 {again.status if again else '결과 없음'}")
    return out
