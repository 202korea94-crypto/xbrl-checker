"""7-5 승인 화면의 모양 (화면 없이 테스트할 수 있는 부분).

색은 검사 화면(ui/view.py)과 같은 규칙 + 역할별 표시
  누가 냈나:  이월(전년 태그) = 회색 / AI 추천 = 파랑 / 코드 검사 = 살구
  사람이 볼 것 = 노랑 바탕, 검사에 걸림 = 장미 글씨
"""

from __future__ import annotations

from html import escape

from app.recommender.chooser import EXTENSION
from app.recommender.decisions import Decision, short
from ui.view import COLORS

ROLE = {
    "이월": ("#eef2f5", "#4f5d68", "이월 · 전년 태그"),
    "AI": ("#e3ecfa", "#2f5597", "AI 추천"),
    "이월+AI": ("#fdf1dc", "#8a5a12", "이월과 AI 가 다름"),
}
CONF = {"high": "확신 높음", "medium": "확신 보통", "low": "확신 낮음", "이월": "전년과 같은 칸"}


def badge(text: str, bg: str, fg: str) -> str:
    return f'<span style="background:{bg};color:{fg};padding:1px 7px;border-radius:10px;font-size:0.8rem">{escape(text)}</span>'


def option_label(q: str | None, info: dict, recommended: str | None) -> str:
    if q == EXTENSION:
        text = "확장 필요 — 회사 확장요소·구성원을 만들어야 함"
    else:
        nm = " · ".join(info.get(q, {}).get("names", [])[:2]) if q else ""
        text = f"{short(q)}" + (f"  ({nm})" if nm else "")
    return ("✓ 추천: " if q == recommended else "") + text


def card_html(d: Decision, info: dict, show_gold: bool = False) -> str:
    bg, fg, role = ROLE.get(d.source, ROLE["AI"])
    parts = [f"<b>{escape(d.label)}</b> &nbsp;{badge(role, bg, fg)}"]
    meta = [CONF.get(d.confidence, d.confidence)]
    if d.agree:
        meta.append(f"3번 중 {d.agree.split('/')[0]}번 같은 답")
    meta.append(f"{d.cells}칸에 적용")
    parts.append(f'<div class="small">{" · ".join(escape(m) for m in meta)}</div>')
    rec = option_label(d.recommended, info, None) if d.recommended else "AI 답이 검증을 통과하지 못함 — 직접 고르세요"
    parts.append(f"추천: <b>{escape(rec)}</b>")
    for c in d.checks:
        parts.append(f'<div style="color:#a3344c">⚠ 코드 검사: {escape(c)}</div>')
    if d.reason:
        parts.append(f'<div class="small">AI 이유: {escape(d.reason)}</div>')
    if show_gold and d.gold:
        ok = d.recommended == d.gold or (d.recommended == EXTENSION and not d.gold.startswith(("ifrs-full:", "dart:")))
        parts.append(f'<div class="small">{"✅" if ok else "❌"} 회사 제출 태그: {escape(short(d.gold))}</div>')
    return "<br>".join(parts[:2]) + "<div style='margin-top:4px'>" + "".join(
        f"<div>{p}</div>" for p in parts[2:]) + "</div>"


def box_class(d: Decision) -> str:
    return "의심" if d.checks else ("사람" if d.needs_human else "참고")


def human_cells(view) -> set[tuple[str, str]]:
    """원래 표에서 노랗게 칠할 칸 — 그 칸을 정하는 행·열 판단 중 하나라도 사람이 볼 것."""
    rows = {d.label for d in view.rows if d.needs_human}
    parts = {d.label for d in view.parts if d.needs_human}
    return {(c["row_label"], c["col_label"]) for c in view.cells
            if c["row_label"] in rows or any(p in parts for p in c["col_label"].split(" / "))}


def check_typed(q: str, kind: str, elements: dict) -> str:
    """사람이 직접 입력한 이름 검사 (코드 몫). 빈 문자열 = 문제없음. elements 가 비면(택소노미 파일 없음) 형식만 본다."""
    from app.recommender.taxonomy import is_standard
    if not q:
        return "이름을 넣으세요"
    if ":" not in q:
        return "접두어가 필요합니다 (ifrs-full: · dart: · 회사 확장은 entity…:)"
    if not is_standard(q):
        return ""                         # 회사 확장요소 — 택소노미에 없는 게 정상
    el = elements.get(q)
    if elements and el is None:
        return "택소노미에 없는 이름입니다 (오타 확인)"
    if el is not None and (kind == "열") != el.is_member:
        return "열 조각에는 구성원(…Member), 행에는 요소를 넣으세요"
    return ""


__all__ = ["check_typed", "COLORS", "ROLE", "badge", "option_label", "card_html", "box_class", "human_cells"]
