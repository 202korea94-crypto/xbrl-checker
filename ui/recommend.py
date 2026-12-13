"""
ui/recommend.py — 태깅 추천 승인 화면 [7-5]

실행:  streamlit run ui/recommend.py
  (AI 를 부르지 않는다. 7-3 에서 저장한 결과를 읽는다 → 먼저 rec_baseline · rec_ai 를 돌려 둘 것)

흐름: 표 고르기 → 원래 표 보기 → 판단마다 추천을 승인하거나 다른 후보·'확장 필요'로 바꾸기
      → 노란(사람이 볼 것) 판단은 '확인함'을 눌러야 저장 가능 → output/recommender/approvals/ 에 승인 기록
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
import streamlit as st

from app.recommender.decisions import apply, build, save
from app.recommender.specs import PPE, SPECS
from app.recommender.taxonomy import load_elements
from app.settings import get_settings
from ui.rec_view import ROLE, badge, box_class, card_html, check_typed, human_cells, option_label
from ui.view import COLORS, fmt

st.set_page_config(page_title="XBRL 태깅 추천 — 승인", page_icon="🏷️", layout="wide")
st.markdown(f"""
<style>
.box {{border-radius:8px;padding:10px 14px;margin:8px 0 2px 0;line-height:1.55}}
.t-의심 {{background:{COLORS['사람']};border-left:4px solid #c25b70}}
.t-사람 {{background:{COLORS['사람']};border-left:4px solid #c9a227}}
.t-참고 {{background:#f7f9fa;border-left:4px solid #c3ccd3}}
.small {{font-size:0.83rem;color:#5b6670}}
</style>""", unsafe_allow_html=True)


@st.cache_resource
def load(group: str, model: str, table: str):
    return build(group, model, spec=SPECS[table])


@st.cache_resource
def elements() -> dict:
    try:
        return load_elements()            # .arelle_cache 의 DART 택소노미 (없으면 빈 사전 → 형식만 검사)
    except Exception:
        return {}


@st.cache_data
def candidate_names(table: str) -> dict:
    return json.loads((SPECS[table].out / "candidates.json").read_text(encoding="utf-8"))


model = get_settings().openai_model

# ---------------- 왼쪽: 표 고르기 ----------------
with st.sidebar:
    st.header("태깅 추천 승인")
    table = st.radio("표 종류", list(SPECS), format_func=lambda k: SPECS[k].name, horizontal=True)
    spec = SPECS[table]
    if not (spec.out / "cells.jsonl").exists():
        st.error(f"{spec.name} 추천 결과가 없습니다. 먼저 `python -m scripts.rec_baseline --table {table}` 과 "
                 f"`python -m scripts.rec_ai --table {table}` 를 실행하세요.")
        st.stop()
    info = candidate_names(table)
    if not spec.trust_high:
        st.warning("이 표 종류는 개발용에서 AI 확신이 검증되지 않아(확신 높음인데 틀린 비율이 높음) AI 판단을 **모두** 사람이 봅니다.")
    group = st.radio("회사 묶음", ["평가", "개발"], horizontal=True,
                     help="평가용 = 지침서를 다듬을 때 보지 않은 회사들")
    views = load(group, model, table)
    if not views:
        st.warning("이 묶음에 표가 없습니다.")
        st.stop()
    label = lambda v: (f"{v.company} · {v.scope}  (사람 {sum(d.needs_human for d in v.decisions)}"
                       f" / 판단 {len(v.decisions)})")
    idx = st.selectbox("표", range(len(views)), format_func=lambda i: label(views[i]))
    view = views[idx]
    only_human = st.toggle("사람이 볼 것만", value=True)
    show_gold = st.toggle("회사 제출 태그와 비교 (데모용)", value=False,
                          help="실제 업무에서는 정답이 없다. 포트폴리오 시연·채점용")
    reviewer = st.text_input("검토자", value="")
    st.caption(f"모델 {model} · 저장된 응답만 읽음 (AI 호출 없음)")

# ---------------- 위: 요약 ----------------
st.subheader(f"{view.company} · {view.scope} — {spec.name}")
st.caption(f"접수번호 {view.rcept_no} · 전년 상태: {view.prior_status}")
human = [d for d in view.decisions if d.needs_human]
c1, c2, c3, c4 = st.columns(4)
c1.metric("칸", len(view.cells))
c2.metric("판단 (행 + 열)", len(view.decisions), help="같은 행은 같은 요소, 같은 열 조각은 같은 구성원 → 판단 하나가 여러 칸을 정함")
c3.metric("사람이 볼 판단", len(human))
c4.metric("자동 통과 판단", len(view.decisions) - len(human))
st.markdown("누가 냈나: " + " ".join(badge(t, b, f) for b, f, t in ROLE.values())
            + f' · <span style="background:{COLORS["사람"]};padding:1px 7px;border-radius:4px">사람이 볼 것</span>'
            + ' · <span style="color:#a3344c">⚠ 코드 검사에 걸림</span>', unsafe_allow_html=True)

with st.expander("원래 표 보기 (노란 칸 = 사람이 볼 판단에 걸린 칸)"):
    hl = human_cells(view)
    df = pd.DataFrame([{"행": c["row_label"], "열": c["col_label"], "값": fmt(c["value"], c["unit"])} for c in view.cells])
    grid = df.pivot_table(index="행", columns="열", values="값", aggfunc="first", sort=False).fillna("")
    st.dataframe(grid.style.apply(lambda col: [f"background-color:{COLORS['사람']}" if (r, col.name) in hl else ""
                                               for r in col.index]), use_container_width=True)

# ---------------- 가운데: 판단마다 승인 ----------------
MORE, TYPE = "__MORE__", "__TYPE__"
chosen: dict[tuple[str, str], str] = {}
bad: list = []          # 직접 입력이 비었거나 택소노미에 없는 판단 → 저장 막음
unchecked = 0


def decision_block(d) -> None:
    global unchecked
    key = f"{view.rcept_no}|{view.scope}|{d.kind}|{d.label}"
    st.markdown(f'<div class="box t-{box_class(d)}">{card_html(d, info, show_gold)}</div>', unsafe_allow_html=True)
    default = d.options.index(d.recommended) if d.recommended in d.options else 0
    opts = d.options + ([MORE] if d.more else []) + [TYPE]
    pick = st.radio("선택", opts, index=default, key=key, horizontal=False, label_visibility="collapsed",
                    format_func=lambda q: f"다른 후보에서 고르기 ({len(d.more)}개 더)" if q == MORE
                    else "직접 입력 — 후보에 맞는 것이 없을 때" if q == TYPE
                    else option_label(q, info, d.recommended))
    if pick == MORE:     # 화면 3개 밖의 AI 후보 — 정답이 4~10위에 있을 때 사람이 고를 수 있게
        pick = st.selectbox("다른 후보", d.more, key=key + "|more", format_func=lambda q: option_label(q, info, None))
    elif pick == TYPE:   # 후보 10개에 정답이 없는 경우(평가용 AI 판단 373개 중 17개) — 사람이 요소 이름을 쓴다
        typed = st.text_input("요소·구성원 이름 (예: ifrs-full:DepreciationPropertyPlantAndEquipment · 열은 …Member)",
                              key=key + "|type").strip()
        problem = check_typed(typed, d.kind, elements())
        if problem:
            st.markdown(f'<div style="color:#a3344c">⚠ {problem}</div>', unsafe_allow_html=True)
            pick = None
        else:
            pick = typed
    if pick is None:
        bad.append(d)
    else:
        chosen[(d.kind, d.label)] = pick
    if d.needs_human and not st.checkbox("확인함", key=key + "|ok"):
        unchecked += 1


for d in view.decisions:                       # 화면에 안 보이는 판단은 추천대로
    if d.recommended is not None:
        chosen[(d.kind, d.label)] = d.recommended
order = lambda ds: sorted(ds, key=lambda d: (not d.checks, not d.needs_human))
tab_r, tab_p = st.tabs([f"행 → 요소 ({len(view.rows)})", f"열 → 구성원 ({len(view.parts)})"])
for tab, ds in ((tab_r, view.rows), (tab_p, view.parts)):
    with tab:
        shown = [d for d in order(ds) if d.needs_human or not only_human]
        if only_human and len(shown) < len(ds):
            st.caption(f"자동 통과 {len(ds) - len(shown)}개는 추천대로 승인됩니다 (왼쪽 '사람이 볼 것만'을 끄면 보고 바꿀 수 있음)")
        for d in shown:
            decision_block(d)

# ---------------- 아래: 승인 후 검사 · 저장 ----------------
st.divider()
missing = [d for d in view.decisions if (d.kind, d.label) not in chosen or d in bad]
after = apply(view, chosen) if not missing else None
if after:
    st.markdown(f"**승인하면**: {after['칸']}칸 중 중복 태그 **{after['중복 태그 칸']}칸** · 확장 필요 **{after['확장 필요 칸']}칸** "
                "(확장 필요 칸은 회사 확장요소·구성원을 만든 뒤 다시 검사)")
blocked = unchecked > 0 or bool(missing) or not reviewer.strip()
why = ("검토자 이름을 넣으세요" if not reviewer.strip() else
       f"사람이 볼 판단 {unchecked}개를 아직 '확인함' 하지 않았습니다" if unchecked else
       f"답이 없거나 직접 입력이 잘못된 판단 {len(missing)}개 — 고르거나 고치세요" if missing else "")
if st.button("이 표 승인 기록 저장", type="primary", disabled=blocked):
    path = save(view, chosen, reviewer.strip(), spec.out)
    st.success(f"저장했습니다: {path}")
elif why:
    st.caption(why)
