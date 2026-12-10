"""
ui/client.py — 화면이 FastAPI 창구를 부르는 곳 [5-1]

화면은 검사 엔진을 직접 import 하지 않는다. 창구(API)만 부른다.
  → 화면을 고쳐도 검사는 그대로, 검사를 고쳐도 화면은 그대로 (4단계에서 창구를 먼저 만든 이유).
  → n8n 도 같은 창구를 부르므로, 화면에서 본 결과와 메일 결과가 항상 같다.
"""

from __future__ import annotations

import os

import httpx

API_URL = os.environ.get("XBRL_API_URL", "http://127.0.0.1:8000")


class ApiUnavailable(Exception):
    """창구 서버가 꺼져 있거나 응답이 이상함 — 화면에 '서버를 켜세요' 안내를 띄운다."""


class ApiClient:
    def __init__(self, base_url: str = API_URL, http: httpx.Client | None = None):
        self.base = base_url.rstrip("/")
        self.http = http or httpx.Client(timeout=15)

    def _call(self, method: str, path: str, **kw) -> dict | list:
        try:
            r = self.http.request(method, self.base + path, **kw)
        except httpx.HTTPError:
            raise ApiUnavailable(f"검사 서버({self.base})에 연결할 수 없습니다") from None
        if r.status_code >= 400:
            detail = r.json().get("detail") if r.headers.get("content-type", "").startswith("application/json") else r.text
            raise ApiUnavailable(f"{r.status_code}: {detail}")
        return r.json()

    def health(self) -> dict:
        return self._call("GET", "/health")

    def rules(self) -> list[dict]:
        return self._call("GET", "/rules")["rules"]

    def validate(self, corp: str, year: int, with_prior: bool = True, refresh: bool = False) -> dict:
        return self._call("POST", "/validate", json={"corp": corp, "year": year, "with_prior": with_prior,
                                                      "refresh": refresh})

    def job(self, job_id: str) -> dict:
        return self._call("GET", f"/jobs/{job_id}")

    def reports(self, corp: str | None = None, year: int | None = None) -> list[dict]:
        params = {k: v for k, v in {"corp": corp, "year": year}.items() if v}
        return self._call("GET", "/reports", params=params)

    def report(self, report_id: str) -> dict:
        return self._call("GET", f"/reports/{report_id}")

    def tables(self, report_id: str, n: int) -> list[dict]:
        """n번째 불일치의 근거를 원래 표 모양으로 [5-2]."""
        return self._call("GET", f"/reports/{report_id}/findings/{n}/tables")
