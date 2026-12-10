"""정정 비교 테스트 — 원본↔정정본에서 바뀐 칸을 실제 정정 유형 이름으로 정확히 분류하는지."""

from decimal import Decimal

from app.evaluation.diff import classify_value, diff
from tests.test_checks import M, fact, factset


def test_classify_value():
    D = Decimal
    assert classify_value(D(100), D(-100)) == "부호"
    assert classify_value(D("34.8"), D("0.348")) == "단위"          # 비율 34.8 → 0.348 (실제 사례)
    assert classify_value(D(43_794_000), D(43_794)) == "단위"       # 외화 천 배 (실제 사례)
    assert classify_value(D(1_234 * M), D(1_235 * M)) == "소액"
    assert classify_value(D(449 * M), D(19 * M)) == "금액"          # 행끼리 값 뒤바뀜 (DL이앤씨)


def test_diff_kinds():
    original = factset(fact("Assets", 300 * M), fact("Liabilities", 100 * M), fact("Equity", 200 * M),
                       fact("Inventories", 50 * M), fact("LongtermBorrowings", 70 * M), fact("Revenue", 9 * M))
    corrected = factset(fact("Assets", 300 * M), fact("Liabilities", -100 * M),             # 부호
                        fact("Equity", 200 * M, decimals="0"),                               # decimals 만
                        fact("Inventories", 50_000 * M),                                     # 단위
                        fact("NoncurrentPortionOfNoncurrentBorrowings", 70 * M),             # 재태깅 (값 같음)
                        fact("CashAndCashEquivalents", 5 * M))                               # 추가 (Revenue 는 삭제)
    by = {c.kind: c for c in diff(original, corrected)}
    assert set(by) == {"부호", "decimals", "단위", "재태깅", "삭제", "추가"}
    assert by["재태깅"].new_concept == "ifrs-full:NoncurrentPortionOfNoncurrentBorrowings"
    assert by["삭제"].concept == "ifrs-full:Revenue" and by["삭제"].context_id
    assert by["추가"].context_id is None                  # 원본에 없던 칸은 체커 결과와 맞춰 볼 열쇠가 없음
    assert (by["decimals"].decimals_before, by["decimals"].decimals_after) == (-6, 0)


def test_identical_filings_have_no_changes():
    fs = factset(fact("Assets", 300 * M), fact("Equity", 200 * M))
    assert diff(fs, fs) == []
