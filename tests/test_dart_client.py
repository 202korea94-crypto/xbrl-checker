"""DART 받기 테스트 — 진짜 DART 대신 가짜 응답(httpx.MockTransport)을 끼워서, 인터넷·인증키 없이 검증한다."""

import io
import json
import zipfile

import httpx
import pytest
from pydantic import SecretStr

from app.sources.dart_client import DartClient, DartError, default_fiscal_year
from scripts.fetch import fetch

KEY = SecretStr("secret-key-999")


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


CORP_XML = """<result>
<list><corp_code>00126380</corp_code><corp_name>삼성전자</corp_name><stock_code>005930</stock_code></list>
<list><corp_code>99999999</corp_code><corp_name>삼성전자</corp_name><stock_code> </stock_code></list>
<list><corp_code>00164779</corp_code><corp_name>에스케이하이닉스</corp_name><stock_code>000660</stock_code></list>
</result>"""

LIST_JSON = {"status": "000", "message": "정상", "list": [
    {"corp_code": "00126380", "corp_name": "삼성전자", "rcept_no": "20260310000001",
     "report_nm": "사업보고서 (2025.12)", "rcept_dt": "20260310"},
    {"corp_code": "00126380", "corp_name": "삼성전자", "rcept_no": "20260402000009",
     "report_nm": "[기재정정]사업보고서 (2025.12)", "rcept_dt": "20260402"},
    {"corp_code": "00126380", "corp_name": "삼성전자", "rcept_no": "20260315000003",
     "report_nm": "사업보고서 (2024.12)", "rcept_dt": "20260315"},       # 다른 연도 → 제외돼야 함
]}

XBRL_ZIP = _zip({"entity00126380_2025-12-31.xbrl": "<xbrl/>", "entity00126380_2025-12-31.xsd": "<schema/>",
                 "entity00126380_2025-12-31_cal.xml": "<linkbase/>"})


def fake_dart(xbrl_response=None, calls=None):
    """요청 주소를 보고 미리 만든 응답을 돌려주는 가짜 DART."""
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request.url.path)
        assert request.url.params["crtfc_key"] == KEY.get_secret_value()   # 키는 매 요청에 들어가야 함
        path = request.url.path
        if path.endswith("corpCode.xml"):
            return httpx.Response(200, content=_zip({"CORPCODE.xml": CORP_XML}))
        if path.endswith("list.json"):
            return httpx.Response(200, json=LIST_JSON)
        if path.endswith("fnlttXbrl.xml"):
            return xbrl_response or httpx.Response(200, content=XBRL_ZIP)
        return httpx.Response(404)
    return DartClient(KEY, http=httpx.Client(transport=httpx.MockTransport(handler)))


def test_find_corp_by_stock_code_and_name():
    c = fake_dart()
    assert c.find_corp("005930").corp_code == "00126380"
    # 이름이 같은 회사가 둘이면 상장사(종목코드 있음)를 고른다
    assert c.find_corp("삼성전자").corp_code == "00126380"


def test_unknown_corp_raises():
    with pytest.raises(DartError, match="일치하는 회사가 없습니다"):
        fake_dart().find_corp("없는회사")


def test_annual_report_uses_latest_correction_of_that_year():
    c = fake_dart()
    f = c.find_annual_report(c.find_corp("005930"), 2025)
    assert f.rcept_no == "20260402000009"           # 정정본, 2024 사업보고서는 제외


def test_download_returns_xbrl_zip():
    c = fake_dart()
    f = c.find_annual_report(c.find_corp("005930"), 2025)
    assert c.download_xbrl(f)[:2] == b"PK"


def test_dart_error_in_xml_is_reported_without_key():
    """zip 대신 에러 XML 이 오면 상태 코드로 알려 주고, 메시지에 인증키가 없어야 한다."""
    err = httpx.Response(200, content="<result><status>013</status><message>조회된 데이타가 없습니다.</message></result>"
                         .encode("utf-8"))
    c = fake_dart(xbrl_response=err)
    f = c.find_annual_report(c.find_corp("005930"), 2025)
    with pytest.raises(DartError) as e:
        c.download_xbrl(f)
    assert e.value.status == "013"
    assert KEY.get_secret_value() not in str(e.value)


def test_network_error_message_hides_key():
    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)   # httpx 기본 메시지는 URL(=키) 포함 가능
    c = DartClient(KEY, http=httpx.Client(transport=httpx.MockTransport(boom)))
    with pytest.raises(DartError) as e:
        c.find_corp("005930")
    assert KEY.get_secret_value() not in str(e.value)


def test_missing_key_is_rejected_early():
    with pytest.raises(ValueError):
        DartClient(SecretStr("  "))


def test_fetch_saves_original_and_manifest_then_skips(tmp_path):
    calls = []
    c = fake_dart(calls=calls)
    meta = fetch("005930", 2025, client=c, raw_dir=tmp_path)
    assert not meta["skipped"]
    zip_file = tmp_path / meta["zip_file"]
    assert zip_file.read_bytes() == XBRL_ZIP                 # 원본 그대로 저장
    saved = json.loads((tmp_path / zip_file.name.replace(".zip", ".json")).read_text(encoding="utf-8"))
    assert saved["filing"]["rcept_no"] == "20260402000009" and len(saved["sha256"]) == 64
    assert "entity00126380_2025-12-31.xbrl" in saved["files_in_zip"]
    # 두 번째 실행: XBRL 을 다시 받지 않는다 (하루 호출 한도 절약)
    n_download = calls.count("/api/fnlttXbrl.xml")
    assert fetch("005930", 2025, client=c, raw_dir=tmp_path)["skipped"]
    assert calls.count("/api/fnlttXbrl.xml") == n_download


def test_default_fiscal_year():
    from datetime import date
    assert default_fiscal_year(date(2026, 12, 1)) == 2025
    assert default_fiscal_year(date(2026, 2, 1)) == 2024        # 3월 제출 전이면 재작년


def test_list_annual_versions_keeps_original_and_corrections_in_order():
    c = fake_dart()
    vs = c.list_annual_versions(c.find_corp("005930"), 2025)
    assert [v.rcept_no for v in vs] == ["20260310000001", "20260402000009"]   # 원본 → 정정, 2024 는 제외



def test_prior_falls_back_to_older_version_when_latest_has_no_xbrl(tmp_path):
    """GS건설 2024 처럼 최종 정정본에 XBRL 이 없으면 그 앞 버전(원본)을 받는다."""
    from scripts.fetch_versions import fetch_prior

    no_xbrl = "<result><status>013</status><message>없음</message></result>".encode("utf-8")

    def handler(request):
        path = request.url.path
        if path.endswith("corpCode.xml"):
            return httpx.Response(200, content=_zip({"CORPCODE.xml": CORP_XML}))
        if path.endswith("list.json"):
            return httpx.Response(200, json=LIST_JSON)
        if request.url.params["rcept_no"] == "20260402000009":                 # 최종 정정본
            return httpx.Response(200, content=no_xbrl)
        return httpx.Response(200, content=XBRL_ZIP)

    c = DartClient(KEY, http=httpx.Client(transport=httpx.MockTransport(handler)))
    msg = fetch_prior("005930", 2025, c, tmp_path)
    assert "이 버전 사용" in msg and (tmp_path / "00126380_2025_20260310000001.zip").exists()


def test_preset_code_with_wrong_expected_name_is_skipped(tmp_path):
    """종목코드를 잘못 적어 다른 회사가 나오면 받지 않는다 (엉뚱한 회사를 정답지에 섞지 않게)."""
    from scripts.fetch_versions import fetch_versions, same_name
    assert same_name("SNT홀딩스", "SNT홀딩스") and same_name("(주)금양", "금양") and not same_name("삼성전자", "금양")
    with pytest.raises(DartError, match="기대한"):
        fetch_versions("005930", 2025, fake_dart(), tmp_path, expected="금양")


def test_corp_list_is_downloaded_once():
    calls = []
    c = fake_dart(calls=calls)
    c.find_corp("005930"), c.find_corp("000660")
    assert calls.count("/api/corpCode.xml") == 1
