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

from app.engine.checks import check_equation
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


def check_liveness(catalog: Catalog, factset: FactSet, report: Report) -> SensitivityReport:
    out = SensitivityReport()
    for result in report.results:
        if result.status != "일치":
            continue
        rule = catalog.get(result.rule_id)
        eq = next(e for e in rule.equations if str(e) == result.equation)
        out.results_checked += 1
        delta = result.tolerance * 10 + 1
        for ev in result.evidence:
            # 근거 숫자 하나만 바꾼 숫자 목록 (원본 Fact 는 frozen 이라 복사본을 만든다)
            target = next(f for f in factset.facts
                          if f.context_id == ev.context_id and f.concept == ev.concept and f.value == ev.value)
            changed = target.model_copy(update={"value": target.value + delta})
            facts = [changed if f is target else f for f in factset.facts]
            out.perturbations += 1
            again = next((r for r in check_equation(rule, eq, facts) if _same_check(r, result)), None)
            if again is not None and again.status == "불일치":
                out.caught += 1
            else:
                out.dead.append(f"{result.rule_id} {result.scope} {result.period_end} {result.equation}: "
                                f"{ev.term} 를 {delta:,} 바꿔도 {again.status if again else '결과 없음'}")
    return out
