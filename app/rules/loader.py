"""
app/rules/loader.py — 규칙 목록(catalog.yaml)을 읽어 Rule 모델로 검사한다 [③ 검사 층, 2-1]

로딩하는 순간 잡는 실수
  - YAML 문법 오류, 모르는 칸 이름(오타), 없는 규칙 종류, 형식이 틀린 계정 이름
  - 같은 ID 가 두 번
  - 종류에 맞지 않는 칸 (equation 인데 식이 없음 등)

데이터와 맞춰 보기 (선택)
  missing_concepts(): 규칙에 적힌 계정이 실제 공시 숫자에 하나도 없으면 알려 준다
  → 계정 이름 오타나, 그 회사가 다른 계정을 쓰는 경우를 규칙을 돌리기 전에 발견
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, field_validator

from app.models import FactSet
from app.rules.schema import Rule

CATALOG = Path(__file__).with_name("catalog.yaml")


class Catalog(BaseModel):
    version: str
    rules: list[Rule]

    @field_validator("rules")
    @classmethod
    def _unique_ids(cls, rules: list[Rule]) -> list[Rule]:
        ids = [r.id for r in rules]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            raise ValueError(f"규칙 ID 중복: {dup}")
        return rules

    def get(self, rule_id: str) -> Rule:
        return next(r for r in self.rules if r.id == rule_id)


def _read_concepts_file(base: Path, name: str) -> list[str]:
    """계정 목록 CSV (DQC 형식: '번호,접두어:이름' 한 줄에 하나) → 계정 이름 목록."""
    path = base / name
    if not path.exists():
        raise ValueError(f"계정 목록 파일이 없습니다: {name}")
    out = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        cell = line.split(",")[-1].strip()
        if cell and ":" in cell:
            out.append(cell)
    return out


def load_catalog(path: Path = CATALOG) -> Catalog:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ValueError(f"{path.name} YAML 문법 오류: {e}") from None
    for rule in data.get("rules", []):
        if rule.get("concepts_file"):
            rule["concepts"] = _read_concepts_file(path.parent, rule["concepts_file"])
    return Catalog.model_validate(data)


def missing_concepts(catalog: Catalog, factset: FactSet) -> dict[str, list[str]]:
    """규칙 ID → 실제 공시에 한 번도 나오지 않는 계정 목록 (없으면 빈 dict)."""
    present = {f.concept for f in factset.facts}
    out = {}
    for rule in catalog.rules:
        missing = sorted(rule.all_concepts() - present)
        if missing:
            out[rule.id] = missing
    return out
