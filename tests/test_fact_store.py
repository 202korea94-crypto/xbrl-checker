"""저장·불러오기 테스트 — 왕복해도 숫자가 하나도 바뀌지 않는지, 원본이 바뀌면 거절하는지."""

import json
from datetime import date

import pytest

from app.models import Fact, FactSet, FilingRef, Period
from app.sources import fact_store


def make_factset(sha="0" * 64) -> FactSet:
    end = Period(kind="instant", end=date(2025, 12, 31))
    year = Period(kind="duration", start=date(2025, 1, 1), end=date(2025, 12, 31))
    facts = [
        Fact(concept="ifrs-full:Assets", label="자산", scope="연결", period=end, unit="KRW", decimals="-6",
             value="566942110000000", context_id="c1"),
        # 정밀도 함정: float 로 저장하면 끝자리가 바뀌는 값
        Fact(concept="ifrs-full:ProfitLoss", label="당기순이익", scope="별도", period=year, unit="KRW", decimals="-6",
             value="9007199254740993", context_id="c2"),
        Fact(concept="ifrs-full:BasicEarningsLossPerShare", label="기본주당이익", scope="연결", period=year,
             unit="KRWEPS", decimals="INF", value="6564.5", context_id="c3"),
        Fact(concept="entity00126380:X", scope="연결", period=end, unit="KRW", decimals="-6", value="-1000000",
             other_dims=(("ifrs-full:ClassesOfAssetsAxis", "ifrs-full:LandMember"),), context_id="c4"),
    ]
    return FactSet(filing=FilingRef(corp_code="00126380", corp_name="삼성전자", fiscal_year=2025,
                                    rcept_no="20260310002820", sha256=sha), facts=facts)


def test_round_trip_keeps_every_value(tmp_path):
    fs = make_factset()
    path = fact_store.save(fs, {"converted": 4}, tmp_path / "x.facts.json", "2.47.6")
    stored = fact_store.load(path)
    assert stored.factset.facts == fs.facts                      # 값·날짜·scope·decimals·조건 전부 같음
    assert stored.factset.facts[2].decimals is None              # INF 유지
    assert stored.factset.facts[3].other_dims == fs.facts[3].other_dims   # tuple 로 복원
    assert stored.arelle_version == "2.47.6" and stored.report == {"converted": 4}


def test_amount_is_stored_as_text_not_float(tmp_path):
    """JSON 에서 금액이 숫자(float)가 아니라 글자로 저장돼야 정밀도가 보존된다."""
    path = fact_store.save(make_factset(), {}, tmp_path / "x.facts.json", "v")
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["factset"]["facts"][1]["value"] == "9007199254740993"


def test_changed_original_zip_is_refused(tmp_path):
    zip_path = tmp_path / "a.zip"
    zip_path.write_bytes(b"PK original")
    path = fact_store.save(make_factset(sha=fact_store.sha256_of(zip_path)), {}, tmp_path / "a.facts.json", "v")
    fact_store.load(path, zip_path)                              # 같은 원본 → 통과
    zip_path.write_bytes(b"PK changed")                          # 원본이 바뀜
    with pytest.raises(fact_store.StaleFactsError, match="지문"):
        fact_store.load(path, zip_path)


def test_old_format_is_refused(tmp_path):
    path = fact_store.save(make_factset(), {}, tmp_path / "x.facts.json", "v")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["format_version"] = 0
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(fact_store.StaleFactsError, match="형식"):
        fact_store.load(path)


def test_tampered_value_is_rejected(tmp_path):
    """손으로 고쳐 이상한 값이 들어가면 불러오는 순간 모델 검사에서 걸린다."""
    path = fact_store.save(make_factset(), {}, tmp_path / "x.facts.json", "v")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["factset"]["facts"][0]["scope"] = "합산"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(Exception):
        fact_store.load(path)
