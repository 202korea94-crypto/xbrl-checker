"""Arelle 계산 불일치 분류 테스트 — Arelle 메시지 모양을 흉내 낸 작은 사전으로."""

from scripts.compare_arelle import classify, parse

CS = "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"


def message(role, scope_member, extra_dims=(), instant="2025-12-31"):
    dims = [[CS, scope_member], *[list(d) for d in extra_dims]]
    return {
        "msg": f"Calculation inconsistent from ifrs-full:Equity in link role http://x/role-{role} "
               f"reported sum [99500000, 100500000] computed sum [89000000, 91000000] context c unit KRW",
        "refs": [{"properties": [["QName", "ifrs-full:Equity"],
                                 ["contextRef", "c", [["entity", "1"], ["instant", instant],
                                                      ["dimensions", f"({len(dims)})", dims]]]]}],
    }


def test_parse_reads_role_scope_dims_and_sums():
    x = parse(message("D210005", "ifrs-full:SeparateMember", [("ifrs-full:X", "dart:ReportedAmountMember")]))
    assert (x.concept, x.role, x.role_scope, x.fact_scope) == ("ifrs-full:Equity", "D210005", "별도", "별도")
    assert x.other_dims == [("ifrs-full:X", "dart:ReportedAmountMember")]
    assert (x.reported, x.computed, x.period) == (100000000, 90000000, "2025-12-31")


def test_classify_four_cases():
    sep, con, extra = "ifrs-full:SeparateMember", "ifrs-full:ConsolidatedMember", [("ifrs-full:X", "dart:R")]
    assert classify(parse(message("D210000", sep))) == "A. 연결/별도 섞임"         # 연결 공식 ← 별도 숫자
    assert classify(parse(message("D210005", sep, extra))) == "B. 본문 아닌 숫자"
    assert classify(parse(message("D210005", con, extra))) == "A+B"
    assert classify(parse(message("D210005", sep))) == "C. 검토 필요"              # 진짜 후보
