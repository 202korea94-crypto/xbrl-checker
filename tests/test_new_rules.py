"""3-1c 새 규칙 테스트 — X07 금액 규모, X08 지분율 범위, X09 본문 전 계정 연속성 (작은 가짜 공시로)."""

import pytest
from pydantic import ValidationError

from app.engine.checks import run
from app.engine.sensitivity import check_liveness
from app.rules.schema import Rule
from tests.test_checks import E24, M, catalog, fact, factset, filing, inst

X07 = dict(id="X07", name="규모", kind="magnitude", severity="경고", description="d", factor=10)
X08 = dict(id="X08", name="지분율", kind="range", severity="오류", description="d", min_value=0, max_value=1,
           concepts=["ifrs-full:ProportionOfOwnershipInterestInSubsidiary"])
X09 = dict(id="X09", name="전 계정", kind="continuity", severity="참고", description="d", all_body=True)
SUB = (("ifrs-full:SignificantInvestmentsInSubsidiariesAxis", "entity1:AMember"),)


def test_magnitude_flags_only_amounts_far_above_total_assets():
    fs = factset(fact("Assets", 300 * M),
                 fact("CommitmentsAmount", 1_000_000 * 300 * M, dims=SUB),   # 약정 금액이 자산의 100만 배 (에스티팜형)
                 fact("Revenue", 2_000 * M))                                  # 자산의 6.7배 — 정상 범위로 둠
    rep = run(catalog(X07), fs)
    assert [r.evidence[0].concept for r in rep.findings] == ["ifrs-full:CommitmentsAmount"]
    assert "단위" in rep.findings[0].reason


def test_magnitude_without_total_assets_is_skipped_not_passed():
    rep = run(catalog(X07), factset(fact("Revenue", 9 * M)))
    assert "X07" in rep.skipped_rules and rep.results == []


def test_range_catches_percent_entered_as_number():
    fs = factset(fact("ProportionOfOwnershipInterestInSubsidiary", "0.52", dims=SUB, unit="PURE", decimals="INF"),
                 fact("ProportionOfOwnershipInterestInSubsidiary", "52.0000", scope="별도", dims=SUB, unit="PURE",
                      decimals="INF"))
    rep = run(catalog(X08), fs)
    assert sorted((r.scope, r.status) for r in rep.results) == [("별도", "불일치"), ("연결", "일치")]
    live = check_liveness(catalog(X08), fs, rep)                # 0.52 + 1 = 1.52 → 불일치로 바뀌어야 살아 있는 검사
    assert live.all_live


def test_all_body_continuity_covers_every_body_concept_and_catches_row_swap():
    # DL이앤씨형: 두 행의 값이 뒤바뀌어도 합계는 그대로 → 전년도 공시의 같은 열과 비교하면 드러남
    cur = filing(2025, fact("ProvisionA", 222 * M, period=inst(E24)), fact("ProvisionB", 27 * M, period=inst(E24)))
    old = filing(2024, fact("ProvisionA", 27 * M, period=inst(E24)), fact("ProvisionB", 222 * M, period=inst(E24)))
    rep = run(catalog(X09), cur, prior=old)
    assert sorted(r.equation.split(" ")[0] for r in rep.findings) == ["ProvisionA", "ProvisionB"]


@pytest.mark.parametrize("bad", [
    dict(X07, factor=None), dict(X07, factor=-1), dict(X08, min_value=2), dict(X09, concepts=["ifrs-full:Assets"]),
    dict(X09, all_body=False),
])
def test_rule_fields_must_match_kind(bad):
    with pytest.raises(ValidationError):
        Rule.model_validate(bad)


def test_continuity_pattern_labels_what_kind_of_difference():
    cur = filing(2025, fact("ProvisionA", 222 * M, period=inst(E24)), fact("ProvisionB", 27 * M, period=inst(E24)),
                 fact("DeferredTaxLiabilityAsset", -50 * M, period=inst(E24)),
                 fact("Revenue", 1_000 * M, period=inst(E24)), fact("Cash", 900 * M, period=inst(E24)))
    old = filing(2024, fact("ProvisionA", 27 * M, period=inst(E24)), fact("ProvisionB", 222 * M, period=inst(E24)),
                 fact("DeferredTaxLiabilityAsset", 50 * M, period=inst(E24)),
                 fact("Revenue", 1_000_000 * M, period=inst(E24)), fact("Cash", 700 * M, period=inst(E24)))
    got = {r.equation.split(" ")[0]: r.pattern for r in run(catalog(X09), cur, prior=old).findings}
    assert got == {"ProvisionA": "행 뒤바뀜", "ProvisionB": "행 뒤바뀜", "DeferredTaxLiabilityAsset": "부호 반대",
                   "Revenue": "단위", "Cash": "기타"}


X10 = dict(id="X10", name="decimals", kind="decimals", severity="경고", description="d")


def test_decimals_contradiction_gs_case():
    """GS건설형: 백만 원 반올림(-6)이라면서 값은 원 단위(692,595) → 모순. 백만 단위로 떨어지면 정상, 주식 수는 제외."""
    fs = factset(fact("TreasuryShares", 692_595), fact("Assets", 300 * M), fact("IssuedCapital", 427_907_450_000, decimals="0"),
                 fact("NumberOfShares", 692_595, unit="SHARES"))
    rep = run(catalog(X10), fs)
    assert [r.evidence[0].concept for r in rep.findings] == ["ifrs-full:TreasuryShares"]


def test_continuity_allows_rounding_accumulation_when_decimals_differ():
    """GS건설형: 작년 공시는 원 단위(decimals 0), 올해 공시는 백만 원(-6). 백만 원 총계는 반올림된 항목들의 합이라
    원 단위 값과 100만 원 넘게 차이 날 수 있음 → 반올림 단위 2배까지는 일치. 그 이상은 그대로 불일치."""
    from app.models import Fact
    cur = filing(2025, fact("Assets", 13_137_701 * M, period=inst(E24)), fact("Equity", 500 * M, period=inst(E24)))
    old = filing(2024, fact("Assets", 13_137_701 * M + 1_184_616, period=inst(E24), decimals="0"),
                 fact("Equity", 500 * M + 5_000_000, period=inst(E24), decimals="0"))
    got = {r.equation.split(" ")[0]: r.status for r in run(catalog(X09), cur, prior=old).results}
    assert got == {"Assets": "일치", "Equity": "불일치"}


X11 = dict(id="X11", name="음수 금지", kind="nonnegative", severity="경고", description="d",
           concepts=["ifrs-full:DepreciationPropertyPlantAndEquipment", "ifrs-full:PurchaseOfTreasuryShares"],
           exclude_member_words=["accumulated"])


def test_nonnegative_catches_sign_in_number_but_skips_contra_members():
    """코스모화학형: 증감표 감가상각비를 음수로 넣음 → 탐지. 감가상각누계액 조건이 붙은 칸은 음수가 정상 → 제외."""
    fs = factset(fact("DepreciationPropertyPlantAndEquipment", -678 * M, dims=SUB),
                 fact("DepreciationPropertyPlantAndEquipment", -5 * M, scope="별도",
                      dims=(("ifrs-full:X", "ifrs-full:AccumulatedDepreciationAndAmortisationMember"),)),
                 fact("PurchaseOfTreasuryShares", 1_811 * M))
    rep = run(catalog(X11), fs)
    assert [(r.scope, r.actual) for r in rep.findings] == [("연결", -678 * M)]


def test_real_catalog_reads_dqc_list_from_file():
    from app.rules.loader import load_catalog
    x11 = load_catalog().get("X11")
    assert len(x11.concepts) > 1400 and "ifrs-full:PurchaseOfTreasuryShares" in x11.concepts
