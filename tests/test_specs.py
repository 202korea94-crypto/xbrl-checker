"""표 종류별 설정 — 유형자산 지침서가 7-3.v3 와 글자 하나까지 같아야 7-3 저장 응답이 맞물린다."""

import hashlib

from app.recommender.chooser import SYSTEM_PROMPT
from app.recommender.specs import PPE, PROVISIONS, TEMPLATE

V3_SHA = "fba1c01c244bbc9f"


def test_ppe_prompt_is_exactly_7_3_v3():
    assert PPE.system_prompt == SYSTEM_PROMPT
    assert hashlib.sha256(PPE.system_prompt.encode()).hexdigest()[:16] == V3_SHA


def test_provisions_prompt_differs_only_in_table_parts():
    common = [s for s in TEMPLATE.split("{") if s]
    p = PROVISIONS.system_prompt
    assert "충당부채 변동표에서" in p and "유형자산" not in p
    for line in ("[출력] 정해진 JSON 형식만.", "후보 id 가 아닌 값", "high 가 아니라 medium 으로 한다", "1번이 정답이라는 뜻이 아니다"):
        assert line in p and line in PPE.system_prompt


def test_untrusted_table_sends_every_ai_decision_to_human():
    """8-1: 개발용에서 확신이 검증되지 않은 표(충당부채)는 AI 확신 high 도 자동 통과시키지 않는다. 이월은 그대로 통과."""
    from app.recommender.decisions import Decision
    assert PPE.trust_high and not PROVISIONS.trust_high
    ai = Decision("행", "전입", "AI", "q", ["q"], "high", trust_high=False)
    carried = Decision("행", "전입", "이월", "q", ["q"], "이월", trust_high=False)
    assert ai.needs_human and not carried.needs_human
    assert not Decision("행", "전입", "AI", "q", ["q"], "high").needs_human
