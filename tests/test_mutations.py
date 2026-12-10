"""오류 심기·판정 테스트 — 심은 오류가 정답지에 정확히 기록되고, 판정(탐지/신호/놓침)이 맞게 나오는지."""

from decimal import Decimal

import pytest

from app.engine.checks import run
from app.evaluation.mutations import NotApplicable, apply, transpose_digits
from app.evaluation.scoring import evidence_ids, judge
from tests.test_checks import M, X01, catalog, fact, factset


def clean():
    # Assets 가 맞는 연결 재무상태표 + 규칙이 안 보는 칸 하나(Inventories)
    return factset(fact("Assets", 300 * M), fact("Liabilities", 120 * M), fact("Equity", 180 * M),
                   fact("Inventories", 50 * M))


def test_transpose_digits_swaps_last_two_reported_digits():
    assert transpose_digits(Decimal(1_234 * M), -6) == 1_243 * M
    assert transpose_digits(Decimal(-1_234 * M), -6) == -1_243 * M
    with pytest.raises(NotApplicable):
        transpose_digits(Decimal(1_244 * M), -6)      # 같은 숫자끼리는 못 바꿈


def test_apply_changes_only_one_cell_and_records_answer():
    fs = clean()
    mutated, m = apply(fs, "단위", 1)
    assert mutated.facts[1].value == 120_000 * M and fs.facts[1].value == 120 * M   # 원본은 그대로
    assert [f.value for i, f in enumerate(mutated.facts) if i != 1] == [f.value for i, f in enumerate(fs.facts) if i != 1]
    assert (m.kind, m.concept, m.before, m.after) == ("단위", "ifrs-full:Liabilities", "120,000,000", "120,000,000,000")


def test_swap_drop_decimals():
    fs = clean()
    swapped, m = apply(fs, "행바꿈", 1, partner=2)
    assert (swapped.facts[1].value, swapped.facts[2].value) == (180 * M, 120 * M) and m.partner_index == 2
    dropped, _ = apply(fs, "누락", 1)
    assert len(dropped.facts) == 3
    dec, _ = apply(fs, "decimals", 1)
    assert dec.facts[1].decimals == -9 and dec.facts[1].value == 120 * M
    with pytest.raises(NotApplicable):
        apply(factset(fact("Assets", 0)), "부호", 0)


def _judge(fs, kind, i, partner=None):
    cat = catalog(X01)
    base = run(cat, fs)
    mutated, m = apply(fs, kind, i, partner)
    p = fs.facts[partner] if partner is not None else None
    return judge(m, base, run(cat, mutated), in_scope=(fs.facts[i].context_id, fs.facts[i].concept) in evidence_ids(base),
                 partner_ctx=(p.context_id, p.concept) if p else None)


def test_verdicts():
    fs = clean()
    assert _judge(fs, "부호", 1).verdict == "탐지" and _judge(fs, "부호", 1).rules == ["X01"]
    assert _judge(fs, "누락", 1).verdict == "신호"                    # 칸이 없어져 판단 불가
    out = _judge(fs, "단위", 3)                                         # 규칙이 안 보는 칸
    assert out.verdict == "놓침" and out.in_scope is False
    assert _judge(fs, "행바꿈", 1, partner=2).verdict == "놓침"         # 부채↔자본 교환은 합이 같아 X01 로는 못 잡음
