"""
app/api/main.py — FastAPI 앱 [⑤ 창구 층, 4-1]

실행 (PC):
  uvicorn app.api.main:app --reload
  → 브라우저에서 http://127.0.0.1:8000/docs  (주소마다 '실행해 보기' 버튼이 있는 설명서가 자동으로 생김)

지금 있는 창구 (4-1)
  GET /health          서버가 살아 있나 + 어떤 엔진·규칙 버전인가
  GET /rules           규칙 목록 (한 줄씩)
  GET /rules/{id}      규칙 하나의 전체 내용 (설명, 대상 계정 전부)

설계 메모
  - 규칙 목록은 서버가 켜질 때 한 번 읽는다(get_catalog 를 캐시). 매 요청마다 YAML·CSV 를 읽을 필요가 없다.
    단, catalog.yaml 을 고치면 서버를 다시 켜야 반영된다 (--reload 로 켜면 코드 변경 시 자동 재시작).
  - get_catalog 를 '의존성'으로 주입한다 → 테스트에서 가짜 규칙 목록으로 바꿔 끼울 수 있다.
  - 이 파일은 '받아서 넘기고 모양을 바꾸는' 일만 한다. 검사 판단은 전부 엔진(app/engine)에 있다.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException

from app.api.schemas import Health, RuleDetail, RuleList, RuleSummary
from app.engine.checks import ENGINE_VERSION
from app.rules.loader import Catalog, load_catalog
from app.rules.schema import Rule

app = FastAPI(
    title="XBRL 태깅 품질 검증기",
    version=ENGINE_VERSION,
    description="DART 사업보고서 XBRL 의 태깅 오류(부호·단위·반올림 자리·합계·연속성 등)를 규칙으로 검사한다. "
                "모든 결과에는 근거 숫자와 원본 위치(context)가 붙는다.",
)


@lru_cache
def get_catalog() -> Catalog:
    return load_catalog()


CatalogDep = Annotated[Catalog, Depends(get_catalog)]


def _summary(rule: Rule) -> dict:
    return dict(id=rule.id, name=rule.name, kind=rule.kind, severity=rule.severity,
                needs_prior_filing=rule.kind == "continuity",
                equations=[str(eq) for eq in rule.equations], concepts_count=len(rule.concepts))


@app.get("/health", response_model=Health, summary="서버 상태와 버전")
def health(catalog: CatalogDep) -> Health:
    return Health(engine_version=ENGINE_VERSION, catalog_version=catalog.version, rules=len(catalog.rules))


@app.get("/rules", response_model=RuleList, summary="규칙 목록")
def list_rules(catalog: CatalogDep) -> RuleList:
    return RuleList(catalog_version=catalog.version, engine_version=ENGINE_VERSION,
                    rules=[RuleSummary(**_summary(r)) for r in catalog.rules])


@app.get("/rules/{rule_id}", response_model=RuleDetail, summary="규칙 하나의 전체 내용",
         responses={404: {"description": "없는 규칙 ID"}})
def get_rule(rule_id: str, catalog: CatalogDep) -> RuleDetail:
    rule = next((r for r in catalog.rules if r.id == rule_id.upper()), None)
    if rule is None:
        raise HTTPException(status_code=404, detail=f"규칙 '{rule_id}' 이 없습니다. 있는 규칙: "
                                                    f"{', '.join(r.id for r in catalog.rules)}")
    return RuleDetail(**_summary(rule), description=rule.description.strip(), concepts=rule.concepts)
