"""규칙 목록 로더 테스트 — 실제 목록은 잘 읽히고, 잘못 적힌 목록은 로딩하는 순간 거절되는지."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.models import Fact, FactSet, FilingRef, Period
from app.rules.loader import load_catalog, missing_concepts
from app.rules.schema import Term


def write(tmp_path, text):
    p = tmp_path / "catalog.yaml"
    p.write_text(text, encoding="utf-8")
    return p


OK_RULE = """
  - id: X01
    name: 등식
    kind: equation
    severity: 오류
    description: d
    equations:
      - total: ifrs-full:Assets
        parts: [ifrs-full:Liabilities, -ifrs-full:Equity]
"""


def test_real_catalog_loads():
    c = load_catalog()
    assert [r.id for r in c.rules] == ["X01", "X02", "X03", "X04", "X05", "X06", "X07", "X08", "X09", "X10", "X11"]
    x04 = c.get("X04")
    assert x04.equations[2].parts[0].period == "prior"                  # 기초현금 = 전기말 현금
    x03 = c.get("X03")
    assert x03.equations[0].scopes == ["연결"]                          # 귀속 구분은 연결만
    assert x03.equations[1].total.dims_key == (
        ("ifrs-full:ComponentsOfEquityAxis", "ifrs-full:EquityAttributableToOwnersOfParentMember"),)


def test_short_form_terms():
    assert Term.model_validate("ifrs-full:Equity").weight == 1
    t = Term.model_validate("-ifrs-full:Equity")
    assert (t.concept, t.weight) == ("ifrs-full:Equity", -1)


@pytest.mark.parametrize("broken, why", [
    (OK_RULE.replace("kind: equation", "kind: magic"), "없는 규칙 종류"),
    (OK_RULE.replace("severity: 오류", "severty: 오류"), "칸 이름 오타"),
    (OK_RULE.replace("ifrs-full:Liabilities", "Liabilities"), "접두어 없는 계정"),
    (OK_RULE.replace("id: X01", "id: R1"), "ID 형식"),
    (OK_RULE.replace("parts: [ifrs-full:Liabilities, -ifrs-full:Equity]", "parts: []"), "구성요소 없음"),
    (OK_RULE.replace("kind: equation", "kind: sign"), "종류와 맞지 않는 칸 (sign 인데 식만 있음)"),
    (OK_RULE + OK_RULE, "ID 중복"),
])
def test_broken_catalog_is_rejected(tmp_path, broken, why):
    with pytest.raises((ValidationError, ValueError)):
        load_catalog(write(tmp_path, f'version: "t"\nrules:{broken}'))


def test_yaml_syntax_error(tmp_path):
    with pytest.raises(ValueError, match="YAML"):
        load_catalog(write(tmp_path, "version: [unclosed\n"))


def test_missing_concepts_against_data(tmp_path):
    """규칙의 계정이 실제 공시 숫자에 없으면 돌리기 전에 알려 준다 (계정 이름 오타 발견용)."""
    c = load_catalog(write(tmp_path, f'version: "t"\nrules:{OK_RULE}'))
    p = Period(kind="instant", end=date(2025, 12, 31))
    fs = FactSet(filing=FilingRef(corp_code="1", corp_name="t", fiscal_year=2025, rcept_no="1", sha256="0" * 64),
                 facts=[Fact(concept=f"ifrs-full:{n}", scope="연결", period=p, unit="KRW", decimals="-6",
                             value="1", context_id="c") for n in ("Assets", "Liabilities")])
    assert missing_concepts(c, fs) == {"X01": ["ifrs-full:Equity"]}
