"""
app/evaluation/scoring.py — 오류를 심은 공시의 검사 결과를 '정상 공시 결과'와 비교해 판정한다 [④ 측정 층, 3-1]

판정 (오류 하나마다 하나)
  탐지   : 새로 생긴 '불일치' 중에 심은 칸(행바꿈이면 상대 칸 포함)이 근거로 들어 있음 → 정확히 잡음
  신호   : 불일치는 없지만 '판단 불가'가 새로 생김 (예: 칸이 없어져서 계산을 못 함) → 사람이 보면 알 수 있음
  놓침   : 결과가 하나도 안 바뀜
  엉뚱함 : 새 불일치가 생겼는데 근거에 심은 칸이 없음 → 엔진이 다른 곳을 탓함 (0 이어야 정상)

비교 기준(key): 규칙·식·scope·기말 — 민감도 검사(2-4)와 같은 기준
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.engine.results import CheckResult, Report
from app.evaluation.mutations import Mutation

Verdict = Literal["탐지", "신호", "놓침", "엉뚱함"]


def _key(r: CheckResult) -> tuple:
    return (r.rule_id, r.equation, r.scope, r.period_end)


class Outcome(BaseModel):
    mutation: Mutation
    verdict: Verdict
    rules: list[str] = []            # 잡은 규칙 (탐지·엉뚱함) 또는 판단 불가가 생긴 규칙 (신호)
    in_scope: bool                   # 정상 공시 검사에서 이 칸이 근거로 쓰였나 (= 규칙이 보는 칸인가)


def evidence_ids(report: Report) -> set[tuple[str, str]]:
    """정상 공시 검사에 근거로 쓰인 이번 공시의 칸들 (context_id, concept) — '규칙 범위 안' 판단용.
    X05 의 '전기 공시' 근거는 다른 파일의 칸이라 뺀다 (context_id 가 우연히 같을 수 있음)."""
    return {(e.context_id, e.concept) for r in report.results for e in r.evidence if e.role != "전기 공시"}


def judge(m: Mutation, baseline: Report, mutated: Report, in_scope: bool,
          partner_ctx: tuple[str, str] | None = None) -> Outcome:
    before = {}
    for r in baseline.results:
        before.setdefault(_key(r), []).append(r.status)
    targets = {(m.context_id, m.concept)} | ({partner_ctx} if partner_ctx else set())

    new_findings, new_unknown = [], []
    for r in mutated.results:
        old = before.get(_key(r), [])
        if r.status == "불일치" and "불일치" not in old:
            new_findings.append(r)
        elif r.status == "판단 불가" and "판단 불가" not in old:
            new_unknown.append(r)
    # 결과가 아예 사라진 경우(예: 합계 칸이 없어져 식 자체를 안 돌림)도 신호로 본다 — 사람이 '검사 수가 줄었다'를 볼 수 있음
    now = {_key(r) for r in mutated.results}           # 한 번만 만든다 (안에 넣으면 결과 수² 만큼 느려짐)
    gone = [k for k in before if k not in now]

    hits = [r for r in new_findings if any((e.context_id, e.concept) in targets for e in r.evidence)]
    if hits:
        return Outcome(mutation=m, verdict="탐지", rules=sorted({r.rule_id for r in hits}), in_scope=in_scope)
    if new_findings:
        return Outcome(mutation=m, verdict="엉뚱함", rules=sorted({r.rule_id for r in new_findings}), in_scope=in_scope)
    if new_unknown or gone:
        rules = {r.rule_id for r in new_unknown} | {k[0] for k in gone}
        return Outcome(mutation=m, verdict="신호", rules=sorted(rules), in_scope=in_scope)
    return Outcome(mutation=m, verdict="놓침", in_scope=in_scope)
