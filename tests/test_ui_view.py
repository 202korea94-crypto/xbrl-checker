"""화면용 변환 함수 테스트 — 색(의심·경고·참고), 금액 표기, 정렬, 사람이 확인할 일."""

from ui.view import counts, finding_rows, headline, members, money, todo, tone


def F(rule="X11", sev="경고", pattern="", diff=None, ev=None):
    return {"rule_id": rule, "rule_name": "규칙", "severity": sev, "status": "불일치", "scope": "연결",
            "period_end": "2024-12-31", "equation": "", "pattern": pattern, "difference": diff, "reason": "",
            "evidence": ev or [{"role": "합계", "concept": "ifrs-full:PurchaseOfTreasuryShares", "label": "자기주식의 취득",
                                "value": "-1811775000000", "period": "2024", "context_id": "C_ifrs-full_X_ifrs-full_FooMember",
                                "rcept_no": ""}]}


def test_money_reads_like_a_statement():
    assert money("-1811775000000") == "-1,811,775백만 원"
    assert money("692595") == "692,595원"           # 백만 원으로 안 떨어지면 원 단위 그대로 (X10 사례)
    assert money("5044459101.08") == "5,044,459,101.08원" and money(None) == "–"   # 원화면 소수도 '원' (금양 X10)


def test_tone_puts_strong_patterns_first():
    assert tone(F(sev="오류")) == "의심"
    assert tone(F(rule="X09", sev="참고", pattern="부호 반대")) == "의심"      # 등급은 참고여도 모양이 강하면 꼭 확인
    assert tone(F()) == "경고" and tone(F(rule="X09", sev="참고", pattern="기타")) == "참고"
    rows = finding_rows([F(), F(rule="X09", sev="참고", pattern="부호 반대"), F(rule="X09", sev="참고", pattern="소액")])
    assert [r["구분"] for r in rows] == ["⚠ 꼭 확인", "확인 권장", "참고"]


def test_todo_and_headline():
    assert "어느 해가 틀렸는지" in todo(F(rule="X09", pattern="부호 반대")) and "부호" in todo(F())
    two = F(rule="X09", ev=[{"role": "이번 공시", "concept": "c", "label": "자기주식의 취득", "value": "1811775000000",
                             "period": "", "context_id": "", "rcept_no": "A", "unit": "KRW"},
                            {"role": "전기 공시", "concept": "c", "label": "자기주식의 취득", "value": "-1811775000000",
                             "period": "", "context_id": "", "rcept_no": "B", "unit": "KRW"}])
    assert headline(two) == "자기주식의 취득 — 이번 공시 1,811,775백만 원 / 전년도 공시 -1,811,775백만 원"
    assert members("CFY2025_ifrs-full_ConsolidatedMember_ifrs-full_ConstructionInProgressMember") == ["ConstructionInProgressMember"]


def test_counts():
    res = {"findings": [F(), F(sev="오류")], "undetermined": [{}], "summary": {"X01": {"일치": 6}, "X11": {"불일치": 2}}}
    assert counts(res) == {"의심": 1, "경고": 1, "참고": 0, "판단 불가": 1, "일치": 6}


def test_table_shows_input_and_display_side_by_side():
    from ui.view import acct, table_html, table_unit
    rows = [{"concept": "a", "label": "배당금 지급", "depth": 0, "value": "10888749000000", "negated": True,
             "flagged": False, "period_start": False},
            {"concept": "b", "label": "자기주식의 취득", "depth": 0, "value": "-1811775000000", "negated": False,
             "flagged": True, "period_start": False}]
    assert table_unit(rows) == (1_000_000, "백만 원")
    assert acct("-1811775000000", 1_000_000) == "(1,811,775)" and acct("10888749000000", 1_000_000, flip=True) == "(10,888,749)"
    html = table_html({"which": "전년도 공시", "title": "[D520000] 현금흐름표", "rcept_no": "R", "trimmed": False, "rows": rows})
    assert html.count("(1,811,775)") == 2 and "#fbe8ec" in html             # 문제의 행 강조, 입력·표시 모두 괄호


# ---- 6-3: 단위를 화면까지 ----
from ui.view import fmt, table_unit  # noqa: E402


def test_units_are_not_all_won():
    """GS건설 지분율 90.0000 이 '원'으로, LG전자 주식선택권 수량이 '-0' 으로 보였던 문제."""
    assert fmt("90.0000", "PURE", "ifrs-full:ProportionOfOwnershipInterestInSubsidiary") == "90 (비율)"
    assert fmt("0.5234", "PURE", "ifrs-full:ProportionOfOwnershipInterestInSubsidiary") == "0.5234 (비율)"
    assert fmt("-96940", "SHARES") == "-96,940주"
    assert fmt("361", "KRWEPS") == "361원/주"
    assert fmt("43794", "USD") == "43,794 USD"
    assert fmt("-1811775000000", "KRW") == "-1,811,775백만 원"
    assert fmt("-1811775000000", "") == "-1,811,775,000,000 (단위 미확인)"   # 복원 못 한 예전 결과 — 원화로 가정 안 함 (E15)
    assert fmt("-96940", "?") == "-96,940 (단위 미확인)"


def test_small_difference_is_not_rounded_to_zero():
    """이삭엔지니어링: 자본변동표·손익계산서 차이 4만 원이 '차이 -0' 으로 보였음."""
    f = F(rule="X03", sev="오류")
    f["difference"], f["unit"] = "-40000", "KRW"
    assert "-40,000원" in headline(f)
    rows = finding_rows([f])
    assert rows[0]["금액"] == "-40,000원"


def test_table_unit_follows_the_column_unit():
    rows = [{"value": "900000"}, {"value": "52"}]
    assert table_unit(rows, "PURE") == (1, "단위 없음")
    assert table_unit([{"value": "90", "flagged": True, "concept": "ifrs-full:ProportionOfOwnershipInterestInSubsidiary"}],
                      "PURE") == (1, "비율")
    assert table_unit(rows, "SHARES") == (1, "주")
    assert table_unit([{"value": "3000000"}], "KRW") == (1_000_000, "백만 원")


def test_pure_is_ratio_or_count_by_concept():
    """[E15-3] LG전자는 주식선택권 '수량'을 PURE 로 태깅 — PURE 를 모두 비율로 읽으면 안 됨."""
    assert fmt("-96940", "PURE", "ifrs-full:NumberOfShareOptionsForfeitedInSharebasedPaymentArrangement") \
        == "-96,940 (수량 (원본 단위 PURE))"
    assert fmt("3", "PURE", "entity:Something") == "3 (단위 없음)"
