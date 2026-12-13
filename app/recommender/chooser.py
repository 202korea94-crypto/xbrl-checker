"""7-3 AI 선택 단계 — 코드가 뽑은 후보 중에서 '고르기만' 한다.

역할 나누기 (프로젝트 원칙: AI 와 일반 코드의 역할을 분리)
  코드: 이월 · 후보 검색(K_AI=10) · 입력 만들기 · AI 출력 검증 · 채점
  AI  : 표 하나를 보고 행마다 요소, 열 조각마다 구성원을 후보 번호(C1~C10)로 고르거나 '확장 필요'(EXTENSION)라고 말한다

왜 칸마다가 아니라 표마다 부르나
  같은 표 안에서 같은 행 라벨이면 정답 요소가 항상 같았다 (평가용 이월 안 된 188행 중 예외 0, 열 조각 271개 중 6).
  → 표 하나 = 호출 한 번. 칸 1,183개를 30번 호출로 처리, 같은 행끼리 답이 엇갈리지도 않는다.

왜 요소 이름을 직접 쓰게 하지 않고 번호만 고르게 하나
  AI 가 그럴듯한 요소 이름을 지어내면 택소노미에 없는 태그가 된다. 번호만 받으면 코드가 '후보 안인가'를 확실히 검사한다.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

PROMPT_VERSION = "7-3.v3"   # v2: 현금흐름표 요소를 코드에서 뺌 + 겹치는 후보면 medium / v3: 3번 물어 다수결 (E19)
N_SAMPLES = 3               # 같은 입력에도 AI 답이 바뀐다 (v1·v2 에서 같은 열 조각이 다른 답 → 35칸이 한꺼번에 뒤집힘)
EXTENSION = "EXTENSION"
CONFIDENCE = ("high", "medium", "low")

SYSTEM_PROMPT = """너는 한국 DART 사업보고서의 XBRL 태깅을 돕는 '후보 선택자'다. 역할은 하나뿐이다:
주석의 유형자산 변동표에서 각 행 라벨에 맞는 요소(concept)와 각 열 라벨 조각에 맞는 구성원(member)을, 주어진 후보 중에서 고른다.

[입력] JSON 하나
- table: 회사, 연결/별도, 표 이름
- rows: 행마다 id, 라벨, 기간 유형(instant=시점 잔액, duration=기간 중 변동), 예시 금액, candidates
- parts: 열 라벨 조각마다 id, 라벨, 이 조각이 쓰인 열 라벨 예시, candidates
- candidates: id(C1~C10), qname(택소노미 요소 이름), names(여러 회사가 이 요소에 붙인 한국어 이름들)
- 후보 순서는 글자가 비슷한 순서일 뿐이다. 1번이 정답이라는 뜻이 아니다.

[판단 기준]
- 행: 이 행이 유형자산의 무엇인지(기초·기말 잔액, 취득, 처분, 감가상각, 손상, 대체, 환율변동, 사업결합, 정부보조금 등) 의미로 고른다.
  유형자산 변동표이므로 유형자산(PropertyPlantAndEquipment) 변동·잔액 요소를 고른다. 현금흐름표 요소(PurchaseOf…, ProceedsFrom… 등)는 변동표 행의 답이 아니다.
  기초·기말 잔액 행은 기간 유형이 instant 이고, 기초와 기말은 날짜로 구분되므로 같은 잔액 요소일 수 있다.
- 열 조각: 축이 두 가지다. ① 유형자산 종류(토지, 건물, 기계장치, 건설중인자산 …) ② 장부금액 구분(취득원가=총장부금액, 감가상각누계액, 손상차손누계액, 정부보조금 …).
  조각이 어느 축인지 먼저 보고 그 축의 구성원을 고른다.
- 확장 필요: 어느 후보도 의미가 맞지 않으면 choice 를 "EXTENSION" 으로 한다. 회사 고유의 항목(표준 택소노미에 없는 자산 종류나 변동 사유)은 회사가 확장요소·확장구성원을 만들어야 하는 칸이다.
  글자가 조금 비슷하다는 이유로 뜻이 다른 후보를 억지로 고르지 않는다.
- confidence: high = 뜻이 분명히 일치하고 그만큼 맞는 다른 후보가 없음 / medium = 그럴듯하지만 뜻이 겹치는 다른 후보도 있음 / low = 근거가 약함(라벨이 모호하거나 비어 있음 포함)
  후보 중 뜻이 겹치는 것이 둘 이상이면(예: 더 넓은 요소와 더 좁은 요소가 같이 있을 때) high 가 아니라 medium 으로 한다. 사람이 그 칸을 다시 보게 하기 위해서다.

[출력] 정해진 JSON 형식만. rows 와 parts 의 모든 id 에 대해 한 번씩, 빠짐없이.
- choice: 그 행·조각의 후보 id(예: "C3") 또는 "EXTENSION"
- reason: 한국어 한 문장

[금지]
- 후보 id 가 아닌 값(요소 이름을 직접 쓰기, 다른 행의 후보 id)을 쓰지 않는다
- 금액을 바꾸거나 계산하지 않는다. 입력에 없는 회사 정보를 지어내지 않는다
"""

_ITEM = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "choice": {"type": "string"},
        "confidence": {"type": "string", "enum": list(CONFIDENCE)},
        "reason": {"type": "string"},
    },
    "required": ["id", "choice", "confidence", "reason"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {"rows": {"type": "array", "items": _ITEM}, "parts": {"type": "array", "items": _ITEM}},
    "required": ["rows", "parts"],
    "additionalProperties": False,
}


CASH_FLOW = re.compile(r"ClassifiedAs(Investing|Operating|Financing)Activities$|^(PurchaseOf|ProceedsFrom)")


def not_cash_flow(qname: str) -> bool:
    """변동표 칸에 현금흐름표 요소는 답이 될 수 없다 → 지침서로 부탁하지 않고 코드가 후보에서 뺀다 (v1 에서 AI 가 금지를 어김).
    주의: 'ClassifiedAsHeldForSale'(매각예정 대체)은 변동표의 정상 요소라 남긴다 — 그래서 '…활동으로 분류된'만 정확히 거른다."""
    return not CASH_FLOW.search(qname.split(":")[-1])


@dataclass
class Table:
    """AI 에 한 번 보낼 단위 = (공시, 연결/별도) 의 유형자산 변동표에서 이월 안 된 칸들."""
    key: tuple[str, str]                                       # (rcept_no, scope)
    payload: dict                                              # AI 에 보내는 JSON
    row_cands: dict[str, list[str]] = field(default_factory=dict)    # R1 → [qname …] (C1 이 0번)
    part_cands: dict[str, list[str]] = field(default_factory=dict)
    row_id: dict[str, str] = field(default_factory=dict)       # 행 라벨 → R1
    part_id: dict[str, str] = field(default_factory=dict)      # 조각 라벨 → P1


@dataclass
class Pick:
    qname: str | None          # 고른 요소/구성원. EXTENSION 이면 'EXTENSION', 검증 실패면 None
    confidence: str
    reason: str


def _cand(qnames: list[str], info: dict) -> list[dict]:
    return [{"id": f"C{i + 1}", "qname": q, "names": info.get(q, {}).get("names", [])[:5]} for i, q in enumerate(qnames)]


def build_tables(cells: list[dict], info: dict, table_name: str = "유형자산 변동표") -> list[Table]:
    """cells: rec_baseline 이 쓴 cells.jsonl 중 이월 안 된 칸. info: candidates.json (qname → 이름들)."""
    tables: dict[tuple[str, str], Table] = {}
    for c in cells:
        key = (c["rcept_no"], c["scope"])
        t = tables.get(key)
        if t is None:
            t = tables[key] = Table(key, {"table": {"company": c["company"], "scope": c["scope"], "name": table_name},
                                          "rows": [], "parts": []})
        if c["row_label"] not in t.row_id:
            rid = f"R{len(t.row_id) + 1}"
            t.row_id[c["row_label"]] = rid
            cands = [q for q in c["concept_top"] if not_cash_flow(q)]
            t.row_cands[rid] = cands
            t.payload["rows"].append({"id": rid, "label": c["row_label"], "period_type": c["period_kind"],
                                      "example_value": c["value"], "candidates": _cand(cands, info)})
        for part, cands in zip(c["col_label"].split(" / "), c["member_top"]):
            if part not in t.part_id:
                pid = f"P{len(t.part_id) + 1}"
                t.part_id[part] = pid
                t.part_cands[pid] = cands
                t.payload["parts"].append({"id": pid, "label": part, "example_column": c["col_label"],
                                           "candidates": _cand(cands, info)})
    return list(tables.values())


def validate(raw: dict, table: Table) -> tuple[dict[str, Pick], list[str]]:
    """AI 출력 검사 (코드 몫). 후보 밖 · 빠진 id · 중복 id 는 답으로 쓰지 않고 문제 목록에 남긴다 → 사람 확인 칸."""
    picks, problems = {}, []
    for kind, cands in (("rows", table.row_cands), ("parts", table.part_cands)):
        seen = set()
        for item in raw.get(kind, []):
            i, ch = item.get("id"), str(item.get("choice", "")).strip()
            conf = item.get("confidence") if item.get("confidence") in CONFIDENCE else "low"
            if i not in cands:
                problems.append(f"{kind}: 없는 id {i}")
                continue
            if i in seen:
                problems.append(f"{kind}: 중복 id {i}")
                continue
            seen.add(i)
            if ch == EXTENSION:
                picks[i] = Pick(EXTENSION, conf, item.get("reason", ""))
            elif ch.startswith("C") and ch[1:].isdigit() and 1 <= int(ch[1:]) <= len(cands[i]):
                picks[i] = Pick(cands[i][int(ch[1:]) - 1], conf, item.get("reason", ""))
            else:
                picks[i] = Pick(None, "low", item.get("reason", ""))
                problems.append(f"{kind}: {i} 의 선택 '{ch}' 는 후보 밖")
        for i in cands:
            if i not in seen:
                picks[i] = Pick(None, "low", "")
                problems.append(f"{kind}: {i} 답 없음")
    return picks, problems


def vote(raws: list[dict]) -> dict:
    """여러 번 받은 답을 id 별 다수결로 합친다 (코드 몫).

    - 모두 같으면: 그 답 + AI 가 낸 확신 중 가장 약한 것
    - 갈렸지만 과반이면: 다수 답 + 확신은 최대 medium (AI 가 high 라 해도) → 사람이 다시 봄
    - 과반 없음: 가장 먼저 나온 최다 답 + low
    AI 의 자기 확신보다 '같은 질문에 같은 답을 하나'가 더 믿을 만한 신호라서.
    """
    order = {c: i for i, c in enumerate(CONFIDENCE)}
    out = {}
    for kind in ("rows", "parts"):
        by_id: dict[str, list[dict]] = {}
        for raw in raws:
            for item in raw.get(kind, []):
                by_id.setdefault(item.get("id"), []).append(item)
        merged = []
        for i, items in by_id.items():
            choice, n = Counter(str(x.get("choice")) for x in items).most_common(1)[0]
            winners = [x for x in items if str(x.get("choice")) == choice]
            conf = max((x.get("confidence") if x.get("confidence") in order else "low" for x in winners), key=order.get)
            if n < len(raws):
                conf = max(conf, "medium", key=order.get)
            if n * 2 <= len(raws):
                conf = "low"
            merged.append({"id": i, "choice": choice, "confidence": conf, "agree": f"{n}/{len(raws)}",
                           "reason": winners[0].get("reason", "")})
        out[kind] = merged
    return out


def cache_key(model: str, payload: dict, sample: int = 0, system: str = SYSTEM_PROMPT, version: str = PROMPT_VERSION) -> str:
    blob = json.dumps({"model": model, "prompt": version, "system": system, "payload": payload, "sample": sample},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:20]


def ask(client, model: str, table: Table, cache_dir: Path, sample: int = 0,
        system: str = SYSTEM_PROMPT, version: str = PROMPT_VERSION) -> dict:
    """표 하나 → AI 응답 (dict). 같은 모델·지침서·입력이면 저장된 응답을 다시 쓴다 → 재현 가능, 비용 0.

    반환: {"raw": 파싱한 JSON 또는 {}, "usage": {...}, "cached": bool, "error": str|None}
    """
    path = cache_dir / f"{cache_key(model, table.payload, sample, system, version)}.json"
    if path.exists():
        rec = json.loads(path.read_text(encoding="utf-8"))
        return {**rec, "cached": True}
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": json.dumps(table.payload, ensure_ascii=False)}],
            response_format={"type": "json_schema", "json_schema": {"name": "tag_choice", "strict": True, "schema": SCHEMA}},
        )
        text = resp.choices[0].message.content or ""
        usage = {"input": resp.usage.prompt_tokens, "output": resp.usage.completion_tokens} if resp.usage else {}
        raw, error = json.loads(text), None
    except json.JSONDecodeError:
        raw, usage, error = {}, {}, "AI 응답이 JSON 이 아님"
    except Exception as e:          # API 실패: 메시지에 키가 섞이지 않도록 종류만 남긴다
        return {"raw": {}, "usage": {}, "cached": False, "error": f"API 실패: {type(e).__name__}"}
    rec = {"model": model, "prompt_version": version, "table": list(table.key), "sample": sample,
           "raw": raw, "usage": usage, "error": error}
    if error is None:                # 실패한 응답은 저장하지 않는다 → 다음 실행 때 다시 시도
        cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**rec, "cached": False}
