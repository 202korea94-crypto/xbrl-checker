"""
ui/view.py — 검사 결과(JSON)를 사람이 읽는 표·문장으로 바꾸는 순수 함수들 [5-1]

Streamlit 없이도 테스트할 수 있게 화면 그리기와 분리했다.

화면 원칙 (JET 화면에서 정한 것 그대로)
  - 역할이 다른 것은 다르게 보인다: 오류·경고·참고, 판단 불가는 다른 색·다른 자리
  - '꼭 의심해 볼 것'은 눈에 띄게, 그러나 눈 아프지 않게 (부드러운 장미색)
  - '사람이 꼭 해야 할 일'은 따로 강조 (부드러운 노랑 상자)
"""

from __future__ import annotations

import re
from decimal import Decimal

# 색: 부드러운 톤 (JET 과 같은 계열)
COLORS = {
    "의심": "#fbe8ec",      # 장미 — 꼭 의심해 볼 것
    "경고": "#fdf1dc",      # 살구 — 확인 권장
    "참고": "#eef2f5",      # 회색빛 — 참고
    "사람": "#fff6d6",      # 노랑 — 사람이 해야 할 일
}

# 꼭 의심해 볼 것: 등급 '오류' 이거나, 두 해 공시가 같은 금액을 반대로/뒤바꿔 넣은 모양 (E6: 사람 검토 14/14 확인)
STRONG_PATTERNS = {"부호 반대", "행 뒤바뀜", "단위"}

# 규칙·모양별로 사람이 확인할 일 (검토 조서의 '확인 절차' 칸에 해당)
TODO = {
    "X01": "재무상태표 원문에서 자산총계와 부채·자본총계를 대조하고, 빠진 행(매각예정자산 등)이 있는지 확인",
    "X02": "재무상태표 원문의 유동·비유동 소계와 총계 대조. 따로 표시한 항목(매각예정 등) 확인",
    "X03": "포괄손익계산서의 지배·비지배 귀속 금액과 당기순이익 대조. 중단영업 재분류 여부 확인",
    "X04": "현금흐름표 기초·기말 현금과 재무상태표 현금 대조. 현금 범위 재분류 여부 확인",
    "X05": "주석의 전기 재작성(오류수정·회계정책 변경) 설명 확인. 설명이 없으면 입력 실수",
    "X06": "숫자에 부호를 넣었는지 확인 (XBRL 은 양수로 넣고 괄호는 표시 설정)",
    "X07": "표의 단위(원·천 원·백만 원)와 통화(원화·외화) 확인",
    "X08": "퍼센트(52)를 비율(0.52)로 바꾸지 않고 넣었는지 확인",
    "X10": "표의 단위와 decimals(반올림 자리) 표기가 맞는지 확인. 정확한 원 단위 값이면 decimals 0",
    "X11": "숫자에 부호를 넣었는지 확인 (XBRL 은 비용·유출·감소도 양수로 넣고 괄호는 표시 설정)",
}
TODO_PATTERN = {
    "부호 반대": "같은 금액이 두 해 공시에서 부호만 반대 — 계정 성격(차변·대변, 이름의 방향)으로 어느 해가 틀렸는지 판단",
    "행 뒤바뀜": "두 계정의 값이 서로 바뀜 — 원문 표에서 어느 행에 태그를 잘못 붙였는지 확인",
    "같은 금액 다른 계정": "같은 금액이 다른 계정에 있음 — 재분류인지 태그 실수인지 원문 표에서 확인",
    "단위": "10의 거듭제곱 배 차이 — 원·천 원·백만 원 단위 혼동 확인",
    "기타": "재작성·재분류인지 주석의 전기 재작성 설명 확인. 설명이 없으면 입력 실수",
    "소액": "반올림 차이일 가능성 높음 — 우선순위 낮음",
}


def money(v: str | None) -> str:
    """원 단위 문자열 → '1,811,775백만 원' 처럼. 백만 원으로 떨어지지 않거나 작은 값은 원 단위 그대로."""
    if v is None:
        return "–"
    d = Decimal(v)
    if d != 0 and d % 1_000_000 == 0 and abs(d) >= 1_000_000:
        return f"{d / 1_000_000:,.0f}백만 원"
    return f"{d:,}원" if d % 1 else f"{d:,.0f}원"


def _plain(d: Decimal) -> str:
    """천 단위 쉼표, 소수는 있는 그대로 (90.0000 → 90, 0.5234 → 0.5234)."""
    d = d.normalize() if d == d.to_integral_value() else d
    return f"{d:,.0f}" if d == d.to_integral_value() else f"{d:,f}".rstrip("0").rstrip(".")


UNKNOWN_UNIT = "?"          # 단위를 복원하지 못한 예전 결과 — 원화로 '가정'하지 않는다 (E15)

# PURE(단위 없음)는 비율일 수도, 수량일 수도 있다 — 계정 이름으로 구분 (E15: LG전자 주식선택권 수량을 PURE 로 태깅)
_RATIO_WORDS = ("Proportion", "Ratio", "Rate", "Percentage", "Percent", "Yield")
_COUNT_WORDS = ("NumberOf", "Number", "Shares", "Quantity", "Count")


def pure_kind(concept: str = "") -> str:
    name = concept.split(":")[-1]
    if any(w in name for w in _RATIO_WORDS):
        return "비율"
    if any(w in name for w in _COUNT_WORDS):
        return "수량"
    return "단위 없음"


def unit_label(unit: str | None, concept: str = "") -> str:
    """표 머리·값 옆에 붙일 단위 이름."""
    unit = (unit or "").upper()
    if unit == "PURE":
        k = pure_kind(concept)
        return {"비율": "비율", "수량": "수량 (원본 단위 PURE)"}.get(k, "단위 없음")
    return {"SHARES": "주", "KRWEPS": "원/주", UNKNOWN_UNIT: "단위 미확인", "": "단위 미확인"}.get(unit, unit)


def fmt(v: str | None, unit: str | None = "", concept: str = "") -> str:
    """값 + 단위. 원화만 백만 원으로 줄이고, 비율·주식 수·외화는 그대로 + 단위 이름.
    작은 차이도 0 으로 뭉개지 않는다 (이삭엔지니어링 4만 원 차이가 '-0' 으로 보였음).
    단위가 비었거나 '?' 면 '단위 미확인' — 예전처럼 원화로 가정하지 않는다 (E15)."""
    unit = (unit or "").upper()
    if v in (None, ""):
        return "–"
    if unit == "KRW":
        return money(v)
    d = Decimal(v)
    if unit in ("", UNKNOWN_UNIT):
        return f"{_plain(d)} (단위 미확인)"
    if unit == "PURE":
        return f"{_plain(d)} ({unit_label(unit, concept)})"
    if unit == "SHARES":
        return f"{_plain(d)}주"
    if unit == "KRWEPS":
        return f"{_plain(d)}원/주"
    return f"{_plain(d)} {unit}"                # USD 등 외화: 통화 코드 그대로


def members(context_id: str) -> list[str]:
    """context 이름에 들어 있는 조건(구성원) 이름 — 어느 표의 어느 행·열인지 짐작하는 단서."""
    names = re.findall(r"_([A-Za-z0-9]+Member)(?=_|$)", context_id)
    return [n for n in names if n not in ("ConsolidatedMember", "SeparateMember")]


def tone(f: dict) -> str:
    """이 불일치의 색 — 의심 / 경고 / 참고."""
    if f["severity"] == "오류" or f.get("pattern") in STRONG_PATTERNS:
        return "의심"
    return "경고" if f["severity"] == "경고" else "참고"


def todo(f: dict) -> str:
    return TODO_PATTERN.get(f.get("pattern") or "", TODO.get(f["rule_id"], "원문과 대조"))


def headline(f: dict) -> str:
    """한 줄 요약: 어떤 계정이 무엇이 이상한가. 두 해 비교(X05·X09)는 두 값을 나란히 — 차이보다 모양이 잘 보임."""
    ev = f["evidence"][0] if f["evidence"] else {}
    label = ev.get("label") or ev.get("concept", "").split(":")[-1]
    roles = {e["role"]: e for e in f["evidence"]}
    unit, c = f.get("unit") or ev.get("unit"), ev.get("concept", "")
    if "이번 공시" in roles and "전기 공시" in roles:
        return (f"{label} — 이번 공시 {fmt(roles['이번 공시']['value'], roles['이번 공시'].get('unit'), c)}"
                f" / 전년도 공시 {fmt(roles['전기 공시']['value'], roles['전기 공시'].get('unit'), c)}")
    what = f"차이 {fmt(f['difference'], unit, c)}" if f.get("difference") else f"값 {fmt(ev.get('value'), unit, c)}"
    return f"{label} — {what}"


ORDER = {"의심": 0, "경고": 1, "참고": 2}


def finding_rows(findings: list[dict]) -> list[dict]:
    """표에 넣을 행들 — 의심 → 경고 → 참고, 그 안에서는 규칙 순."""
    rows = []
    for i, f in enumerate(findings):
        ev = f["evidence"][0] if f["evidence"] else {}
        rows.append({
            "_i": i, "_tone": tone(f),
            "구분": {"의심": "⚠ 꼭 확인", "경고": "확인 권장", "참고": "참고"}[tone(f)],
            "규칙": f"{f['rule_id']} {f['rule_name']}",
            "연결/별도": f["scope"], "기말": f["period_end"],
            "계정": ev.get("label") or ev.get("concept", ""),
            "모양": f.get("pattern") or "",
            "금액": fmt(f["difference"], f.get("unit") or ev.get("unit"), ev.get("concept", "")) if f.get("difference")
                    else fmt(ev.get("value"), ev.get("unit"), ev.get("concept", "")),
        })
    return sorted(rows, key=lambda r: (ORDER[r["_tone"]], r["규칙"], r["연결/별도"], r["기말"]))


def counts(result: dict) -> dict[str, int]:
    rows = finding_rows(result["findings"])
    out = {"의심": 0, "경고": 0, "참고": 0}
    for r in rows:
        out[r["_tone"]] += 1
    out["판단 불가"] = len(result["undetermined"])
    out["일치"] = sum(v.get("일치", 0) for v in result["summary"].values())
    return out


# ---- 5-2: 원래 표 모양 ----
def table_unit(rows: list[dict], unit: str | None = "") -> tuple[int, str]:
    """표 전체를 백만 원으로 보여 줄 수 있으면 백만 원, 아니면 원 (표 안에서 단위를 섞지 않는다).
    원화가 아니면 줄이지 않고 그 단위 이름 그대로 (비율·수량·주·원/주·외화). PURE 는 문제의 행 계정으로 구분."""
    unit = (unit or "KRW").upper()
    if unit != "KRW":
        flagged = next((r.get("concept", "") for r in rows if r.get("flagged")), "")
        return 1, unit_label(unit, flagged)
    vals = [Decimal(r["value"]) for r in rows if r.get("value") not in (None, "")]
    if vals and all(v % 1_000_000 == 0 for v in vals):
        return 1_000_000, "백만 원"
    return 1, "원"


def acct(v: str | None, scale: int, flip: bool = False) -> str:
    """회계 표기: 음수는 괄호. flip=True 면 괄호 설정(음수 라벨)을 반영한 '화면 표시' 값."""
    if v in (None, ""):
        return ""
    d = Decimal(v) / scale * (-1 if flip else 1)
    s = _plain(abs(d))
    return f"({s})" if d < 0 else s


def table_html(t: dict) -> str:
    """표 하나를 HTML 로. 문제의 행은 장미색, 입력값과 화면 표시가 다른 행(괄호 설정)은 표시 칸에 밑줄."""
    scale, unit = table_unit(t["rows"], t.get("unit"))
    esc = lambda x: (x or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    body = []
    for r in t["rows"]:
        bg = f"background:{COLORS['의심']};font-weight:600;" if r["flagged"] else ""
        shown = acct(r["value"], scale, r["negated"])
        mark = ' style="text-decoration:underline dotted"' if r["negated"] and r["value"] else ""
        label = ("&nbsp;" * 4 * r["depth"]) + esc(r["label"]) + (" (기초)" if r["period_start"] else "")
        raw = acct(r["value"], scale)
        if r["period_start"] and r["value"] in (None, ""):      # 기초금액을 공시에서 못 찾음 — 빈칸 대신 분명히 (E15)
            bg, raw = f"background:{COLORS['사람']};", "확인 불가"
            shown = "직전 기말 금액 없음"
        body.append(f'<tr style="{bg}"><td>{label}</td><td style="text-align:right">{raw}</td>'
                    f'<td style="text-align:right"{mark}>{shown}</td></tr>')
    return (f'<div style="font-weight:600;margin:4px 0">{esc(t["which"])} · {esc(t["title"])}</div>'
            f'<div style="font-size:0.8rem;color:#5b6670;margin-bottom:4px">접수번호 {esc(t["rcept_no"])} · 단위 {unit}'
            f'{" · 표의 일부(문제의 행 앞뒤)" if t["trimmed"] else ""}</div>'
            + (f'<div style="font-size:0.8rem;background:{COLORS["사람"]};padding:2px 6px;margin-bottom:4px">'
               f'{esc(t["note"])}</div>' if t.get("note") else "")
            + '<table style="width:100%;border-collapse:collapse;font-size:0.9rem;font-variant-numeric:tabular-nums">'
            '<tr style="border-bottom:1px solid #999"><th style="text-align:left">계정</th>'
            '<th style="text-align:right">입력값</th><th style="text-align:right">화면 표시</th></tr>'
            + "".join(body) + "</table>")
