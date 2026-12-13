"""7-2 추천기 기준선 — 검색이 '답을 몰래 보지 않는지', 단위·기간 걸러내기가 되는지."""

from app.recommender.baselines import Lexicon, b0, b1, carry_index, dice, norm, rank_concepts
from app.recommender.dataset import PPE_AXIS, Cell, clean
from app.recommender.taxonomy import Element, type_fits

D = "ifrs-full:DepreciationPropertyPlantAndEquipment"
ELEMENTS = {
    D: Element(D, "duration", "", False, False, "monetaryItemType"),
    "ifrs-full:DepreciationExpense": Element("ifrs-full:DepreciationExpense", "duration", "", False, False, "monetaryItemType"),
    "ifrs-full:DateOfAcquisition2013": Element("ifrs-full:DateOfAcquisition2013", "duration", "", False, False, "dateItemType"),
    "ifrs-full:PropertyPlantAndEquipment": Element("ifrs-full:PropertyPlantAndEquipment", "instant", "debit", False, False, "monetaryItemType"),
    "entity1:MyDepreciation": Element("entity1:MyDepreciation", "duration", "", False, False, "monetaryItemType"),
}
LABELS = {D: "감가상각비, 유형자산", "ifrs-full:DepreciationExpense": "감가상각비", "ifrs-full:DateOfAcquisition2013": "취득일",
          "ifrs-full:PropertyPlantAndEquipment": "유형자산", "entity1:MyDepreciation": "감가상각비"}


def lex(**concepts):
    lx = Lexicon()
    for q, lab in LABELS.items():
        lx.add_concept(q, lab)
    for q, names in concepts.items():
        for n in names:
            lx.add_concept(q, n)
    lx.add_member("ifrs-full:MachineryMember", "기계장치")
    return lx


def cell(row, kind="duration", unit="KRW", col="기계장치", gold=D):
    return Cell(company="x", rcept_no="1", scope="연결", period_kind=kind, row_label=row, col_label=col, value="1",
                unit=unit, gold_concept=gold, gold_dims=((PPE_AXIS, "ifrs-full:MachineryMember"),))


def test_text_helpers():
    assert norm("감가상각비, 유형자산") == "감가상각비유형자산" and clean("기계장치 [구성요소]") == "기계장치"
    assert dice("감가상각비", "감가상각비") == 1.0 and dice("취득", "감가상각비") == 0.0


def test_search_filters_by_period_type_unit_and_never_suggests_extensions():
    got = rank_concepts(cell("감가상각비"), lex(), ELEMENTS)
    assert got[0] == D                                     # 표 맥락(유형자산) 가산으로 일반 감가상각비보다 앞
    assert "entity1:MyDepreciation" not in got             # 남의 회사 확장요소는 후보 아님
    assert "ifrs-full:PropertyPlantAndEquipment" not in got   # 잔액(instant)은 증감(duration) 칸 후보 아님
    assert "ifrs-full:DateOfAcquisition2013" not in rank_concepts(cell("취득"), lex(), ELEMENTS)   # 금액 칸에 날짜형 X
    assert type_fits("sharesItemType", "SHARES") and not type_fits("monetaryItemType", "SHARES")


def test_carry_forward_needs_same_row_and_column_text():
    prior = [cell("감가상각비, 유형자산")]
    idx = carry_index(prior)
    assert b0(cell("감가상각비, 유형자산"), idx).concept == D
    assert b0(cell("감가상각비"), idx).source == "없음"          # 표시 라벨만 바뀌어도 이월은 깨진다 (금양 2025)
    g = b1(cell("감가상각비"), idx, lex(), ELEMENTS)
    assert g.source == "검색" and g.concept == D and g.dims == ("ifrs-full:MachineryMember",)


def test_aliases_from_printed_labels_find_short_row_names():
    """[7-2b] '취득'처럼 짧게 찍힌 행은 표준 라벨로는 못 찾음 → 다른 회사들이 같은 요소에 붙인 표시 라벨(별칭)로 찾는다."""
    A = "ifrs-full:AdditionsOtherThanThroughBusinessCombinationsPropertyPlantAndEquipment"
    elements = {**ELEMENTS, A: Element(A, "duration", "debit", False, False, "monetaryItemType")}
    labels_only = lex()
    labels_only.add_concept(A, "사업결합을 통한 취득 이외의 증가, 유형자산")
    with_alias = lex(**{A: ["취득"]})
    with_alias.add_concept(A, "사업결합을 통한 취득 이외의 증가, 유형자산")
    assert rank_concepts(cell("취득"), with_alias, elements)[0] == A
    assert A in rank_concepts(cell("취득"), labels_only, elements)            # 표준 라벨만으로도 후보 안엔 있음 (10개)


def test_lexicon_never_holds_extensions():
    lx = Lexicon()
    lx.add_concept("entity1:X", "취득")
    lx.add_member("entity1:YMember", "기계")
    assert not lx.concepts and not lx.members
