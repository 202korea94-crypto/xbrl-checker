"""
app/engine/results.py — 검사 결과의 모양 [③ 검사 층 → ⑤ 창구(API)로 나가는 형식, 2-3]

CheckResult = 식 하나 × scope(연결/별도) × 기말 하나에 대한 판정
  status
    일치       : 허용오차 안에서 맞음
    불일치     : 허용오차를 넘음 → 발견사항 (severity 는 규칙에서)
    판단 불가  : 필요한 숫자가 없거나 하나로 정해지지 않음 → '일치'로 넘기지 않고 이유를 남김
  evidence   : 계산에 쓴 숫자 전부 (계정·이름·값·반올림·원본 context) → 사람이 원본에서 다시 확인 가능

Report = 공시 하나에 대한 검사 전체 + 무엇으로 검사했는지(규칙 버전, 원본 지문)
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.models import FilingRef, Scope

Status = Literal["일치", "불일치", "판단 불가"]


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: Literal["합계", "구성요소", "이번 공시", "전기 공시"]
    rcept_no: str = ""            # 어느 공시의 숫자인가 (X05 처럼 공시 2개를 비교할 때 구분)
    term: str                     # 규칙 목록의 항 표기 (예: -Equity, ProfitLoss[NoncontrollingInterestsMember])
    concept: str
    label: str | None
    weight: int
    value: Decimal
    decimals: int | None
    period: str
    context_id: str
    unit: str = ""                # KRW·PURE(비율)·SHARES(주식 수)·USD… — 화면이 '원'으로 가정하지 않게 (6-3)


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    rule_name: str
    severity: str
    equation: str                 # 사람이 읽는 식: Assets = Liabilities + Equity
    note: str = ""
    scope: Scope
    period_end: date
    status: Status
    actual: Decimal | None = None
    expected: Decimal | None = None
    difference: Decimal | None = None
    tolerance: Decimal | None = None
    excess: Decimal | None = None
    evidence: list[Evidence] = []
    reason: str = ""              # 판단 불가·불일치일 때 사람이 읽을 설명
    pattern: str = ""             # 연속성 불일치의 모양: 부호 반대 / 행 뒤바뀜 / 단위 / 같은 금액 다른 계정 / 소액 / 기타 (3-1d, 0.4.0)

    @property
    def is_finding(self) -> bool:
        return self.status == "불일치"


class Report(BaseModel):
    filing: FilingRef
    prior_filing: FilingRef | None = None   # X05(연속성)에 쓴 전기 공시
    catalog_version: str
    engine_version: str
    created_at: str
    results: list[CheckResult]
    skipped_rules: dict[str, str] = {}      # 아직 실행하지 않은 규칙 → 이유 (예: X05 공시 2개 필요)
    prior_status: str = ""                  # 전년도 공시: 사용 / DART 에 없음 / 받기·읽기 실패 / 요청 안 함 (파이프라인이 채움)

    @property
    def findings(self) -> list[CheckResult]:
        return [r for r in self.results if r.is_finding]

    def summary(self) -> dict[str, dict[str, int]]:
        """규칙별 상태 개수: {'X01': {'일치': 6}, ...}"""
        out: dict[str, Counter] = {}
        for r in self.results:
            out.setdefault(r.rule_id, Counter())[r.status] += 1
        return {k: dict(v) for k, v in out.items()}
