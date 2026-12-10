"""창구(API) 테스트 — 서버를 실제로 켜지 않고 TestClient 로 요청을 흉내 낸다."""

from fastapi.testclient import TestClient

from app.api.main import app, get_catalog
from tests.test_checks import X01, catalog
from tests.test_new_rules import X09

client = TestClient(app)


def test_health_reports_versions():
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["rules"] == 11 and body["catalog_version"].startswith("2026.12")


def test_rules_list_is_summary_only():
    rules = client.get("/rules").json()["rules"]
    assert [x["id"] for x in rules][:3] == ["X01", "X02", "X03"]
    x11 = next(x for x in rules if x["id"] == "X11")
    assert x11["concepts_count"] > 1400 and "concepts" not in x11          # 목록에서는 개수만
    assert next(x for x in rules if x["id"] == "X01")["equations"] == ["Assets = Liabilities + Equity"]


def test_rule_detail_and_404():
    d = client.get("/rules/x09").json()                                   # 소문자도 받아 줌
    assert d["id"] == "X09" and d["needs_prior_filing"] is True and d["description"]
    r = client.get("/rules/X99")
    assert r.status_code == 404 and "X01" in r.json()["detail"]


def test_catalog_can_be_swapped_for_tests():
    """의존성 주입: 가짜 규칙 목록으로 바꿔 끼우면 창구도 그걸 쓴다 (엔진·창구가 분리돼 있다는 증거)."""
    app.dependency_overrides[get_catalog] = lambda: catalog(X01, X09)
    try:
        assert [x["id"] for x in client.get("/rules").json()["rules"]] == ["X01", "X09"]
        assert client.get("/health").json()["catalog_version"] == "test"
    finally:
        app.dependency_overrides.clear()
