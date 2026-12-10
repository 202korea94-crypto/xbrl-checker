"""
app/sources/dart_client.py — Open DART 에서 XBRL 원본을 받아 온다 [① 받기 층]

받아 오는 순서 (Open DART API 3개)
  1. corpCode.xml  : 전체 회사 목록 zip → 회사명·종목코드로 고유번호(corp_code, 8자리) 찾기
  2. list.json     : 그 회사의 정기공시 중 '사업보고서' 찾기 → 접수번호(rcept_no, 14자리)
  3. fnlttXbrl.xml : 접수번호로 XBRL 원본 zip 받기 (instance .xbrl + 회사 확장 스키마 + linkbase)

설계 메모
  - 이 파일은 "받기"만 한다. XBRL 을 읽거나 검사하지 않는다 (그건 ② 읽기, ③ 검사 층의 일).
  - httpx.Client 를 밖에서 넣을 수 있게 했다 → 테스트에서 가짜 DART 응답(MockTransport)을 끼워 넣어
    인터넷·인증키 없이도 테스트할 수 있다.
  - 인증키는 URL 쿼리에 들어간다 (DART 방식). 그래서 에러 메시지에 URL 을 절대 넣지 않는다
    → httpx 의 기본 에러 메시지는 URL 을 포함하므로, 직접 감싸서 키가 화면·로그에 새지 않게 한다.
"""

import io
import json
import zipfile
from datetime import date
from xml.etree import ElementTree

import httpx
from pydantic import BaseModel, SecretStr

BASE_URL = "https://opendart.fss.or.kr/api"

# DART 응답 상태 코드 중 자주 보는 것 (000 = 정상)
STATUS_TEXT = {
    "010": "등록되지 않은 인증키", "011": "사용할 수 없는 인증키", "012": "접근할 수 없는 IP",
    "013": "조회된 데이터 없음", "020": "요청 제한 초과 (하루 호출 한도)", "100": "요청 값 오류",
    "800": "시스템 점검 중", "900": "정의되지 않은 오류",
}
ANNUAL_REPORT_CODE = "11011"     # 사업보고서 (반기 11012, 1분기 11013, 3분기 11014)


# ===== 주고받는 데이터의 모양 (Pydantic) =====
class Corp(BaseModel):
    corp_code: str               # DART 고유번호 8자리
    corp_name: str
    stock_code: str = ""         # 상장사만 있음 (6자리)


class Filing(BaseModel):
    rcept_no: str                # 접수번호 14자리 — XBRL 을 받을 때 쓰는 열쇠
    report_nm: str               # 예: "사업보고서 (2025.12)", "[기재정정]사업보고서 (2025.12)"
    rcept_dt: str                # 접수일 YYYYMMDD
    corp_code: str
    corp_name: str


class DartError(Exception):
    """DART 가 정상(000)이 아닌 상태를 돌려줬거나 통신에 실패. 메시지에 인증키·URL 을 넣지 않는다."""

    def __init__(self, status: str, message: str):
        self.status = status
        super().__init__(f"[DART {status}] {STATUS_TEXT.get(status, '')} {message}".strip())


# ===== 클라이언트 =====
class DartClient:
    def __init__(self, api_key: SecretStr, http: httpx.Client | None = None):
        if api_key is None or not api_key.get_secret_value().strip():
            raise ValueError("DART 인증키가 없습니다. .env 의 DART_API_KEY 를 확인하세요.")
        self._key = api_key
        self._http = http or httpx.Client(timeout=60)
        self._corps: list[Corp] | None = None      # 회사 목록은 한 번만 받는다 (여러 회사를 연달아 받을 때 호출 절약)

    def _get(self, endpoint: str, **params) -> httpx.Response:
        """GET 요청. 실패해도 URL(=인증키 포함)이 에러 메시지에 나오지 않게 감싼다."""
        params["crtfc_key"] = self._key.get_secret_value()
        try:
            resp = self._http.get(f"{BASE_URL}/{endpoint}", params=params)
        except httpx.HTTPError as e:
            raise DartError("NET", f"{endpoint} 연결 실패 ({type(e).__name__})") from None
        if resp.status_code != 200:
            raise DartError("HTTP", f"{endpoint} 응답 코드 {resp.status_code}")
        return resp

    @staticmethod
    def _zip_or_error(resp: httpx.Response, endpoint: str) -> zipfile.ZipFile:
        """zip 을 기대한 API 가 zip 대신 에러(XML/JSON)를 돌려주는 경우를 구분한다.
        zip 파일은 항상 'PK' 두 글자로 시작한다."""
        if resp.content[:2] == b"PK":
            return zipfile.ZipFile(io.BytesIO(resp.content))
        status, message = "900", f"{endpoint}: zip 이 아닌 응답"
        text = resp.content.decode("utf-8", errors="replace")
        try:                                   # JSON 형식 에러
            body = json.loads(text)
            status, message = body.get("status", status), body.get("message", message)
        except ValueError:                     # XML 형식 에러: <result><status>..</status><message>..</message>
            try:
                root = ElementTree.fromstring(text)
                status = root.findtext("status", status)
                message = root.findtext("message", message)
            except ElementTree.ParseError:
                pass
        raise DartError(status, message)

    # 1) 회사 찾기
    def find_corp(self, query: str) -> Corp:
        """회사명(정확히 일치), 종목코드(6자리) 또는 DART 고유번호(8자리)로 회사를 찾는다.
        이름이 같은 회사가 여럿이면 상장사(종목코드 있음)를 우선하고, 그래도 여럿이면 에러 (잘못 고르지 않게)."""
        if self._corps is None:
            z = self._zip_or_error(self._get("corpCode.xml"), "corpCode.xml")
            root = ElementTree.fromstring(z.read(z.namelist()[0]))
            self._corps = [Corp(corp_code=e.findtext("corp_code", "").strip(), corp_name=e.findtext("corp_name", "").strip(),
                                stock_code=(e.findtext("stock_code") or "").strip())
                           for e in root.iter("list")]
        corps = self._corps
        q = query.strip()
        # 고유번호(8자리)도 받는다 — 전년도 공시를 받을 때 파이프라인이 고유번호로 부름 (6-1 에서 발견: 종목코드만 받아
        # 처음 보는 회사의 전년도 공시를 못 받고 '전년도 없이 검사'로 넘어가던 문제)
        if q.isdigit() and len(q) == 8:
            hits = [c for c in corps if c.corp_code == q]
        elif q.isdigit():
            hits = [c for c in corps if c.stock_code == q]
        else:
            hits = [c for c in corps if c.corp_name == q]
        if len(hits) > 1:
            hits = [c for c in hits if c.stock_code] or hits
        if not hits:
            raise DartError("013", f"'{q}' 와 일치하는 회사가 없습니다 (회사명은 정확히, 또는 종목코드 6자리)")
        if len(hits) > 1:
            names = ", ".join(f"{c.corp_name}({c.corp_code})" for c in hits[:5])
            raise DartError("100", f"'{q}' 와 일치하는 회사가 여럿입니다: {names} — 종목코드로 지정하세요")
        return hits[0]

    # 2) 사업보고서 찾기
    def find_annual_report(self, corp: Corp, fiscal_year: int) -> Filing:
        """fiscal_year 사업연도의 사업보고서. 보통 다음 해 3월에 제출되므로 다음 해 1년을 검색한다.
        정정 공시가 있으면 마지막으로 정정된 것을 쓴다 (last_reprt_at=Y + 가장 늦은 접수일)."""
        body = self._get("list.json", corp_code=corp.corp_code,
                         bgn_de=f"{fiscal_year + 1}0101", end_de=f"{fiscal_year + 1}1231",
                         pblntf_ty="A", pblntf_detail_ty="A001", last_reprt_at="Y", page_count="100").json()
        if body.get("status") != "000":
            raise DartError(body.get("status", "900"), body.get("message", ""))
        hits = [Filing(**{k: d.get(k, "") for k in Filing.model_fields}) for d in body.get("list", [])
                if "사업보고서" in d.get("report_nm", "") and f"({fiscal_year}.12)" in d.get("report_nm", "")]
        if not hits:
            raise DartError("013", f"{corp.corp_name} {fiscal_year} 사업연도 사업보고서를 찾지 못했습니다")
        return max(hits, key=lambda f: (f.rcept_dt, f.rcept_no))

    # 2-c) 기간 안에 새로 나온 사업보고서 전체 (n8n 감시용) [6-1]
    def list_annual_reports_between(self, bgn_de: str, end_de: str, max_pages: int = 20) -> list[dict]:
        """bgn_de~end_de(YYYYMMDD) 에 접수된 사업보고서(정정 포함, 첨부정정 제외). 회사를 정하지 않으면 DART 는
        3개월 이내 기간만 받는다. 결과가 없으면(013) 빈 목록."""
        out, page = [], 1
        while page <= max_pages:
            body = self._get("list.json", bgn_de=bgn_de, end_de=end_de, pblntf_ty="A", pblntf_detail_ty="A001",
                             page_no=str(page), page_count="100").json()
            if body.get("status") == "013":
                break
            if body.get("status") != "000":
                raise DartError(body.get("status", "900"), body.get("message", ""))
            out += [d for d in body.get("list", []) if "사업보고서" in d.get("report_nm", "")
                    and "첨부" not in d.get("report_nm", "")]
            if page >= int(body.get("total_page", 1)):
                break
            page += 1
        return out

    # 2-b) 같은 사업보고서의 모든 버전 (원본 + 정정본들) [3-1b]
    def list_annual_versions(self, corp: Corp, fiscal_year: int) -> list[Filing]:
        """원본과 정정본을 제출 순서대로. last_reprt_at=N 이면 정정 전 원본도 목록에 남는다.
        [첨부정정]은 첨부서류(감사보고서 등)만 바꾼 것이라 제외한다."""
        body = self._get("list.json", corp_code=corp.corp_code,
                         bgn_de=f"{fiscal_year + 1}0101", end_de=f"{fiscal_year + 1}1231",
                         pblntf_ty="A", pblntf_detail_ty="A001", last_reprt_at="N", page_count="100").json()
        if body.get("status") != "000":
            raise DartError(body.get("status", "900"), body.get("message", ""))
        hits = [Filing(**{k: d.get(k, "") for k in Filing.model_fields}) for d in body.get("list", [])
                if "사업보고서" in d.get("report_nm", "") and f"({fiscal_year}.12)" in d.get("report_nm", "")
                and "첨부" not in d.get("report_nm", "")]
        return sorted(hits, key=lambda f: (f.rcept_dt, f.rcept_no))

    # 3) XBRL 원본 받기
    def download_xbrl(self, filing: Filing, reprt_code: str = ANNUAL_REPORT_CODE) -> bytes:
        """XBRL zip 원본(바이트). 내용이 XBRL 묶음인지(.xbrl 파일이 있는지)까지 확인한다."""
        resp = self._get("fnlttXbrl.xml", rcept_no=filing.rcept_no, reprt_code=reprt_code)
        z = self._zip_or_error(resp, "fnlttXbrl.xml")
        if not any(n.endswith(".xbrl") for n in z.namelist()):
            raise DartError("900", f"받은 zip 에 .xbrl 파일이 없습니다: {z.namelist()[:5]}")
        return resp.content


def default_fiscal_year(today: date | None = None) -> int:
    """기본 사업연도: 작년 (올해 3월이면 작년 사업보고서가 이미 제출돼 있음).
    1~3월이면 아직 제출 전일 수 있어 재작년으로."""
    today = today or date.today()
    return today.year - 1 if today.month >= 4 else today.year - 2
