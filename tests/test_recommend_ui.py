"""7-5 승인 화면 — 판단 목록(코드)과 화면이 실제로 뜨는지 (저장된 7-3 결과가 있을 때만)."""

import json
from pathlib import Path

import pytest

from app.recommender.decisions import Decision, TableView, apply, save
from ui.rec_view import box_class, card_html, human_cells, option_label

HAS_RESULTS = Path("output/recommender/ai_cache").exists() and Path("output/recommender/cells.jsonl").exists()


def cell(row, col, concept="A", member="M", src="검색"):
    return {"row_label": row, "col_label": col, "rcept_no": "1", "scope": "연결", "period": "2025",
            "gold_concept": concept, "gold_dims": [["X", member]], "source": src, "value": "1", "unit": "KRW"}


def test_needs_human_rules():
    assert not Decision("행", "취득", "AI", "q", ["q"], "high").needs_human
    assert Decision("행", "취득", "AI", "q", ["q"], "medium").needs_human
    assert Decision("행", "취득", "AI", "EXTENSION", ["q"], "high").needs_human
    assert Decision("행", "취득", "AI", None, ["q"], "high").needs_human
    assert Decision("행", "취득", "AI", "q", ["q"], "high", checks=["중복"]).needs_human
    assert not Decision("행", "취득", "이월", "q", ["q"], "이월").needs_human


def test_apply_rechecks_after_human_choice(tmp_path):
    rows = [Decision("행", "처분", "AI", "A", ["A", "B"], "high"), Decision("행", "폐기", "AI", "A", ["A", "B"], "high")]
    parts = [Decision("열", "건물", "AI", "M", ["M"], "high")]
    v = TableView("1", "연결", "가", "", [cell("처분", "건물"), cell("폐기", "건물")], rows, parts)
    assert apply(v, {})["중복 태그 칸"] == 2                          # 두 행이 같은 태그
    assert apply(v, {("행", "폐기"): "B"})["중복 태그 칸"] == 0         # 사람이 한쪽을 바꾸면 사라짐
    rec = json.loads(save(v, {("행", "폐기"): "B"}, "검토자", tmp_path).read_text(encoding="utf-8"))
    assert [d["action"] for d in rec["decisions"]] == ["승인", "수정", "승인"] and rec["reviewer"] == "검토자"


def test_view_helpers():
    d = Decision("행", "처분<b>", "AI", "ifrs-full:X", ["ifrs-full:X", "EXTENSION"], "low", "2/3", "이유", ["중복"], 3, "ifrs-full:X")
    html = card_html(d, {"ifrs-full:X": {"names": ["처분"]}}, show_gold=True)
    assert "&lt;b&gt;" in html and "✅" in html and "2번 같은 답" in html      # 라벨은 이스케이프
    assert box_class(d) == "의심"
    assert option_label("ifrs-full:X", {}, "ifrs-full:X").startswith("✓ 추천")
    assert option_label("EXTENSION", {}, None).startswith("확장 필요")
    v = TableView("1", "연결", "가", "", [cell("처분", "건물"), cell("취득", "기계")],
                  [d, Decision("행", "취득", "AI", "q", ["q"], "high")], [Decision("열", "건물", "AI", "m", ["m"], "high")])
    assert human_cells(v) == set()                       # 라벨이 다르면(처분<b> ≠ 처분) 칠하지 않음
    v.rows[0].label = "처분"
    assert human_cells(v) == {("처분", "건물")}


@pytest.mark.skipif(not HAS_RESULTS, reason="7-3 결과(ai_cache) 없음")
def test_app_renders_and_blocks_save_until_checked():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file("../ui/recommend.py", default_timeout=60).run()
    assert not at.exception
    assert at.button[0].disabled                          # 검토자 이름도 확인도 없으면 저장 못 함
    assert any("판단" in m.label for m in at.metric)


def test_typed_name_checked_against_taxonomy():
    from app.recommender.taxonomy import Element
    from ui.rec_view import check_typed
    A = "ifrs-full:AdditionsOtherThanThroughBusinessCombinationsPropertyPlantAndEquipment"
    els = {A: Element(A, "duration", "debit", False, False, "monetaryItemType"),
           "ifrs-full:MachineryMember": Element("ifrs-full:MachineryMember", "duration", "", True, True)}
    assert check_typed(A, "행", els) == ""
    assert "택소노미에 없는" in check_typed("ifrs-full:AdditionOther", "행", els)      # 오타
    assert "구성원" in check_typed(A, "열", els)                                     # 열에 요소
    assert check_typed("entity00164742:ToolsMember", "열", els) == ""                # 회사 확장은 통과
    assert "접두어" in check_typed("Additions", "행", els) and check_typed("", "행", els)
