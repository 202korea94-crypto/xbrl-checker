"""표 모양 꺼내기 테스트 — 아주 작은 가짜 공시 zip(_pre.xml·_lab-ko.xml·xsd)으로."""

import zipfile

from app.sources.presentation import table_for
from tests.test_checks import E24, M, fact, factset, inst

L = 'xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"'
ROLE = "http://dart.fss.or.kr/role/ifrs/dart_2024-06-30_role-D520000"


def loc(n, c):
    return f'<link:loc xlink:label="{n}" xlink:href="x.xsd#ifrs-full_{c}"/>'


def fake_zip(path):
    pre = (f'<link:linkbase {L}><link:presentationLink xlink:role="{ROLE}">'
           + loc("p", "FinancingAbstract") + loc("a", "DividendsPaid") + loc("b", "PurchaseOfTreasuryShares")
           + '<link:presentationArc xlink:from="p" xlink:to="a" order="1" '
             'preferredLabel="http://www.xbrl.org/2009/role/negatedLabel"/>'
           + '<link:presentationArc xlink:from="p" xlink:to="b" order="2"/>'
           + "</link:presentationLink></link:linkbase>")
    lab = (f'<link:linkbase {L}><link:labelLink>' + loc("x", "DividendsPaid")
           + '<link:label xlink:label="t" xlink:role="http://www.xbrl.org/2003/role/label">배당금 지급</link:label>'
           + '<link:labelArc xlink:from="x" xlink:to="t"/></link:labelLink></link:linkbase>')
    xsd = (f'<schema {L}><link:roleType roleURI="{ROLE}"><link:definition>[D520000] 현금흐름표 - 연결 | Cash flows'
           '</link:definition></link:roleType></schema>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("e_pre.xml", pre), z.writestr("e_lab-ko.xml", lab), z.writestr("e.xsd", xsd)


def test_table_rebuilds_rows_in_order_with_negated_flag(tmp_path):
    fake_zip(tmp_path / "f.zip")
    fs = factset(fact("DividendsPaid", 10_888 * M, period=inst(E24)),
                 fact("PurchaseOfTreasuryShares", -1_811 * M, period=inst(E24)))
    target = fs.facts[1]
    t = table_for(tmp_path / "f.zip", fs, target.concept, target.context_id)
    assert t.title == "[D520000] 현금흐름표 - 연결" and t.role == "D520000"
    assert [(r.label, r.negated, r.flagged, r.value) for r in t.rows] == [
        ("배당금 지급", True, False, str(10_888 * M)),                    # 라벨 파일에서 이름, 괄호 설정 읽음
        ("PurchaseOfTreasuryShares", False, True, str(-1_811 * M))]       # 문제의 행 표시


def test_unknown_fact_returns_none(tmp_path):
    fake_zip(tmp_path / "f.zip")
    assert table_for(tmp_path / "f.zip", factset(fact("Assets", 1)), "ifrs-full:Assets", "없는-context") is None


# ---- 6-3: 두 해 공시를 같은 표로 ----
from app.sources.presentation import candidate_roles, common_role  # noqa: E402

SCE = "http://dart.fss.or.kr/role/ifrs/dart_2024-06-30_role-D610000"


def two_role_zip(path):
    """자기주식 취득이 현금흐름표(D520000)와 자본변동표(D610000) 두 표에 다 있는 공시."""
    def link(role, parent):
        return (f'<link:presentationLink xlink:role="{role}">' + loc("p", parent) + loc("b", "PurchaseOfTreasuryShares")
                + '<link:presentationArc xlink:from="p" xlink:to="b" order="1"/></link:presentationLink>')
    pre = f'<link:linkbase {L}>' + link(ROLE, "FinancingAbstract") + link(SCE, "EquityAbstract") + "</link:linkbase>"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("e_pre.xml", pre), z.writestr("e_lab-ko.xml", f"<link:linkbase {L}/>"), z.writestr("e.xsd", f"<schema {L}/>")


def test_same_table_is_chosen_for_both_filings(tmp_path):
    """삼성전자 자기주식 취득: 한 해는 자본변동표, 다른 해는 현금흐름표가 열려 비교가 어긋났던 문제."""
    two_role_zip(tmp_path / "a.zip")
    fs = factset(fact("PurchaseOfTreasuryShares", 5 * M, period=inst(E24)))
    f = fs.facts[0]
    cands = candidate_roles(tmp_path / "a.zip", fs, f.concept, f.context_id)
    assert set(cands) == {"D520000", "D610000"}
    assert common_role([["D520000", "D610000"], ["D610000"]]) == "D610000"     # 두 공시에 다 있는 표
    assert common_role([["D520000"], ["D610000"]]) is None                     # 없으면 None → 화면에 '표가 다름' 안내
    for code in ("D520000", "D610000"):
        assert table_for(tmp_path / "a.zip", fs, f.concept, f.context_id, role_code=code).role == code
