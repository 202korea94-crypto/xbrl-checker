"""7-3 AI 선택 단계 — 실제 API 없이 '코드 몫'(입력 만들기·출력 검증·캐시·채점)만 검사."""

import json
from types import SimpleNamespace

from app.recommender.chooser import EXTENSION, ask, build_tables, validate
from scripts.rec_ai import grade

PPE = "ifrs-full:PropertyPlantAndEquipment"
DEP = "ifrs-full:DepreciationPropertyPlantAndEquipment"
BLD, MAC = "ifrs-full:BuildingsMember", "ifrs-full:MachineryMember"


def cell(row, col, concept=DEP, member=BLD):
    return {"company": "가", "rcept_no": "1", "scope": "연결", "row_label": row, "col_label": col, "period_kind": "duration",
            "value": "-10", "concept_top": [DEP, PPE], "member_top": [[BLD, MAC]], "gold_concept": concept,
            "gold_dims": [["ifrs-full:ClassesOfPropertyPlantAndEquipmentAxis", member]], "b1": DEP, "b1_dims": [BLD]}


def test_one_table_unique_rows_and_parts():
    t, = build_tables([cell("감가상각", "건물"), cell("감가상각", "기계"), cell("취득", "건물")], {DEP: {"names": ["감가상각비"]}})
    assert [r["label"] for r in t.payload["rows"]] == ["감가상각", "취득"]
    assert [p["label"] for p in t.payload["parts"]] == ["건물", "기계"]
    assert t.payload["rows"][0]["candidates"][0] == {"id": "C1", "qname": DEP, "names": ["감가상각비"]}


def test_validate_maps_ids_and_rejects_outside_candidates():
    t, = build_tables([cell("감가상각", "건물"), cell("취득", "기계")], {})
    raw = {"rows": [{"id": "R1", "choice": "C2", "confidence": "high", "reason": ""},
                    {"id": "R2", "choice": PPE, "confidence": "high", "reason": ""}],     # 요소 이름을 직접 씀 → 거부
           "parts": [{"id": "P1", "choice": EXTENSION, "confidence": "medium", "reason": ""}]}  # P2 빠짐
    picks, probs = validate(raw, t)
    assert picks["R1"].qname == PPE
    assert picks["R2"].qname is None and picks["R2"].confidence == "low"
    assert picks["P1"].qname == EXTENSION and picks["P2"].qname is None
    assert len(probs) == 2


def test_grade_extension_is_right_only_for_company_extensions():
    ext = cell("감가상각", "공구", member="entity1:ToolsMember")
    P = lambda q, c="high": SimpleNamespace(qname=q, confidence=c)
    assert grade(ext, P(DEP), [P(EXTENSION)])["최종"]
    assert not grade(ext, P(DEP), [P(MAC)])["최종"]
    g = grade(cell("감가상각", "건물"), P(DEP), [P(EXTENSION, "low")])
    assert not g["최종"] and g["확신"] == "low" and g["확장 표시"]
    assert not grade(ext, P(DEP), [P(EXTENSION)])["B1"]          # 검색만으론 확장 칸을 맞힐 수 없음


class FakeClient:
    def __init__(self):
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls += 1
        assert kw["response_format"]["json_schema"]["strict"] is True
        body = {"rows": [{"id": "R1", "choice": "C1", "confidence": "high", "reason": "감가상각"}], "parts": []}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(body)))],
                               usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20))


def test_ask_caches_so_rerun_costs_nothing(tmp_path):
    t, = build_tables([cell("감가상각", "건물")], {})
    fc = FakeClient()
    first, second = ask(fc, "m", t, tmp_path), ask(fc, "m", t, tmp_path)
    assert fc.calls == 1 and not first["cached"] and second["cached"]
    assert second["raw"]["rows"][0]["choice"] == "C1"


def test_api_failure_is_not_cached_and_hides_message(tmp_path):
    t, = build_tables([cell("감가상각", "건물")], {})

    def boom(**kw):
        raise RuntimeError("secret sk-xxx in url")
    rec = ask(SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom))), "m", t, tmp_path)
    assert rec["error"] == "API 실패: RuntimeError" and not list(tmp_path.iterdir())


def test_cash_flow_elements_dropped_but_held_for_sale_kept():
    from app.recommender.chooser import not_cash_flow
    assert not not_cash_flow("ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities")
    assert not not_cash_flow("ifrs-full:ProceedsFromSalesOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities")
    assert not_cash_flow("ifrs-full:DecreaseThroughClassifiedAsHeldForSalePropertyPlantAndEquipment")
    c = cell("취득", "건물")
    c["concept_top"] = ["ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", DEP]
    t, = build_tables([c], {})
    assert t.row_cands["R1"] == [DEP] and t.payload["rows"][0]["candidates"][0]["id"] == "C1"


def test_vote_majority_and_split_lowers_confidence():
    from app.recommender.chooser import vote
    r = lambda ch, conf="high": {"rows": [{"id": "R1", "choice": ch, "confidence": conf, "reason": ""}], "parts": []}
    same = vote([r("C1"), r("C1"), r("C1", "medium")])["rows"][0]
    assert (same["choice"], same["confidence"], same["agree"]) == ("C1", "medium", "3/3")
    split = vote([r("C1"), r("C2"), r("C1")])["rows"][0]
    assert (split["choice"], split["confidence"]) == ("C1", "medium")          # AI 는 high 였어도
    none = vote([r("C1"), r("C2"), r("C3")])["rows"][0]
    assert none["confidence"] == "low"


def test_samples_cached_separately(tmp_path):
    t, = build_tables([cell("감가상각", "건물")], {})
    fc = FakeClient()
    for k in range(3):
        ask(fc, "m", t, tmp_path, k)
    ask(fc, "m", t, tmp_path, 1)
    assert fc.calls == 3 and len(list(tmp_path.iterdir())) == 3


def test_report_right_accepts_carried_company_extension():
    from scripts.rec_report import right
    assert right("entity1:ToolsMember", "entity1:ToolsMember")      # 이월: 그 회사 작년 확장을 그대로
    assert right("EXTENSION", "entity1:ToolsMember")                # AI: 확장 필요라고 판단
    assert not right("ifrs-full:MachineryMember", "entity1:ToolsMember")
    assert not right("EXTENSION", "ifrs-full:MachineryMember")


def test_duplicate_tag_rule():
    from app.recommender.review import duplicate_tags, other_asset
    base = {"rcept_no": "1", "scope": "연결", "period": "2025"}
    rows = [{**base, "c": "A", "d": ["M"]}, {**base, "c": "A", "d": ["M"]}, {**base, "c": "A", "d": ["N"]},
            {**base, "c": "EXTENSION", "d": ["M"]}, {**base, "c": "EXTENSION", "d": ["M"]}]
    assert duplicate_tags(rows, "c", "d") == {0, 1}                 # 확장 필요 칸끼리는 태그가 없으니 검사 안 함
    assert other_asset("ifrs-full:AcquisitionsThroughBusinessCombinationsIntangibleAssetsOtherThanGoodwill")
    assert not other_asset("ifrs-full:DecreaseThroughClassifiedAsHeldForSalePropertyPlantAndEquipment")
