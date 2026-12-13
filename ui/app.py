"""
ui/app.py — 검토자용 결과 화면 [5-1]

실행 (PC, 창 두 개):
  창 1: uvicorn app.api.main:app          ← 검사 창구 (먼저 켜기)
  창 2: streamlit run ui/app.py           ← 이 화면 (브라우저가 자동으로 열림)

화면 흐름
  왼쪽: ① 검사 요청 (회사·연도) 또는 ② 지난 검사 불러오기
  가운데: 요약 숫자 → 불일치 목록(꼭 확인 → 확인 권장 → 참고) → 고른 항목의 근거와 '사람이 확인할 것'
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # streamlit 은 ui/ 만 경로에 넣으므로 프로젝트 루트 추가

import pandas as pd
import streamlit as st

from ui.client import API_URL, ApiClient, ApiUnavailable
from ui.view import COLORS, counts, finding_rows, fmt, headline, members, table_html, todo, tone

st.set_page_config(page_title="XBRL 태깅 검사", page_icon="🔎", layout="wide")
st.markdown(f"""
<style>
.box {{border-radius:8px;padding:12px 14px;margin:6px 0 10px 0;line-height:1.55}}
.box b {{font-weight:600}}
.t-의심 {{background:{COLORS['의심']};border-left:4px solid #c25b70}}
.t-경고 {{background:{COLORS['경고']};border-left:4px solid #c9892f}}
.t-참고 {{background:{COLORS['참고']};border-left:4px solid #8a9aa6}}
.t-사람 {{background:{COLORS['사람']};border-left:4px solid #c9a227}}
.small {{font-size:0.85rem;color:#5b6670}}
</style>""", unsafe_allow_html=True)

client = ApiClient()


def box(kind: str, html: str) -> None:
    st.markdown(f'<div class="box t-{kind}">{html}</div>', unsafe_allow_html=True)


def esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------------- 왼쪽: 요청과 지난 결과 ----------------
with st.sidebar:
    st.header("검사")
    try:
        h = client.health()
        st.caption(f"🟢 검사 서버 연결됨 · 엔진 {h['engine_version']} · 규칙 {h['catalog_version']} ({h['rules']}개)")
        online = True
    except ApiUnavailable as e:
        st.error(f"검사 서버가 꺼져 있습니다.\n\n다른 창에서 `uvicorn app.api.main:app` 을 실행한 뒤 새로고침하세요.\n\n({e})")
        online = False

    with st.form("req"):
        st.subheader("① 새로 검사")
        corp = st.text_input("회사", "005930", help="종목코드 6자리 추천 (예: 005930 삼성전자). DART 고유번호나 정확한 회사명도 됨")
        year = st.number_input("사업연도", min_value=2015, max_value=2100, value=2025, step=1)
        with_prior = st.checkbox("전년도 공시와도 비교", True, help="X05·X09(전기 숫자 연속성)를 돌리려면 필요")
        refresh = st.checkbox("DART 에서 다시 받기", False, help="새 정정공시가 났는지 확인할 때만. 평소엔 받아 둔 공시를 씀")
        go = st.form_submit_button("검사하기", type="primary", disabled=not online, use_container_width=True)

    if go:
        acc = client.validate(corp.strip(), int(year), with_prior, refresh)
        with st.status("검사 중…", expanded=True) as status:
            st.write(f"접수번호 `{acc['job_id']}`" + (" (같은 요청이 이미 진행 중이라 그 작업을 이어 봄)" if acc["duplicate"] else ""))
            started = time.time()
            while True:
                job = client.job(acc["job_id"])
                status.update(label=f"{job['status']} · {job['step'] or '대기'} · {time.time() - started:.0f}초")
                if job["status"] in ("완료", "실패"):
                    break
                time.sleep(1)
            if job["status"] == "완료":
                status.update(label="검사 완료", state="complete", expanded=False)
                st.session_state["report"] = {"report_id": job["job_id"], "status": "완료", "corp": job["corp"],
                                              "year": job["year"], "finished_at": job["finished_at"],
                                              "notes": job["notes"], "result": job["result"]}
            else:
                status.update(label="검사 실패", state="error")
                st.error(job["error"])

    st.subheader("② 지난 검사")
    past = client.reports() if online else []
    if past:
        labels = {r["report_id"]: f"{r.get('corp_name') or r['corp']} {r['year']} · {(r['finished_at'] or '')[5:16]} · "
                                  f"{'실패' if r['status'] == '실패' else '불일치 ' + str(r['findings'])}" for r in past}
        pick = st.selectbox("불러오기", list(labels), format_func=labels.get, index=None, placeholder="저장된 결과 고르기")
        if pick and st.session_state.get("report", {}).get("report_id") != pick:
            st.session_state["report"] = client.report(pick)
    else:
        st.caption("저장된 결과가 아직 없습니다.")
    st.caption(f"창구 주소: {API_URL}")


# ---------------- 가운데: 결과 ----------------
# 메일의 '자세히 보기' 링크(?report=접수번호)로 들어오면 그 결과를 바로 연다 [6-1]
linked = st.query_params.get("report")
if linked and online and st.session_state.get("report", {}).get("report_id") != linked \
        and st.session_state.get("_opened_link") != linked:
    st.session_state["_opened_link"] = linked
    try:
        st.session_state["report"] = client.report(linked)
    except ApiUnavailable as e:
        st.warning(f"링크의 결과를 열 수 없습니다: {e}")
rep = st.session_state.get("report")
st.title("XBRL 태깅 검사")

with st.expander("처음이라면: 이 화면 읽는 법", expanded=rep is None):
    st.markdown("""
- **무엇을 검사하나**: DART 사업보고서의 XBRL(재무제표·주석 숫자에 붙인 꼬리표)이 맞게 붙었는지. 재무제표 자체가 아니라 **꼬리표를 붙이는 과정의 실수**(부호·단위·반올림 자리·합계·두 해 연속성)를 찾는다.
- **일치 / 불일치 / 판단 불가**: 규칙대로 맞음 / 안 맞음 / 필요한 숫자가 없거나 하나로 정해지지 않아 판단하지 않음(없는 숫자를 0으로 보지 않는다).
- **색**: <span style="background:#fbe8ec;padding:1px 6px;border-radius:4px">⚠ 꼭 확인</span> 등급 '오류'이거나 두 해 공시가 같은 금액을 반대로·뒤바꿔 넣은 모양 ·
  <span style="background:#fdf1dc;padding:1px 6px;border-radius:4px">확인 권장</span> ·
  <span style="background:#eef2f5;padding:1px 6px;border-radius:4px">참고</span> ·
  <span style="background:#fff6d6;padding:1px 6px;border-radius:4px">사람이 확인할 것</span> 기계가 판단하지 못하는 부분
- **연결 / 별도**: 같은 공시 안에 연결재무제표와 별도재무제표 숫자가 함께 들어 있다. 섞어 계산하지 않는다.
- **원본 위치(context)**: 근거 숫자마다 붙은 이름. 원본 .xbrl 파일에서 이 이름으로 그 숫자를 다시 찾을 수 있다.
""", unsafe_allow_html=True)

if rep is None:
    st.info("왼쪽에서 회사와 연도를 넣고 **검사하기**를 누르거나, 지난 검사를 불러오세요.")
    st.stop()

if rep["status"] == "실패" or not rep.get("result"):
    st.error(f"이 검사는 실패했습니다: {rep.get('error')}")
    st.stop()

res = rep["result"]
f0, pf = res["filing"], res.get("prior_filing")
st.subheader(f"{f0['corp_name']} {f0['fiscal_year']} 사업보고서")
st.markdown(
    f'<span class="small">접수번호 {f0["rcept_no"]} · 전년도 비교 '
    f'{"%s 공시(%s)" % (pf["fiscal_year"], pf["rcept_no"]) if pf else "없음"} · 규칙 {res["catalog_version"]} · '
    f'엔진 {res["engine_version"]} · 검사 {(rep.get("finished_at") or "")[:16].replace("T", " ")}</span>',
    unsafe_allow_html=True)

c = counts(res)
cols = st.columns(5)
cols[0].metric("⚠ 꼭 확인", c["의심"])
cols[1].metric("확인 권장", c["경고"])
cols[2].metric("참고", c["참고"])
cols[3].metric("판단 불가", c["판단 불가"], help="필요한 숫자가 없어 판단하지 않은 검사 — 아래 접힌 칸")
cols[4].metric("일치", c["일치"])
if res["skipped_rules"]:
    st.caption("실행 안 한 규칙: " + " · ".join(f"{k} ({v})" for k, v in res["skipped_rules"].items()))

# 합계 누락은 '검사 자체를 못 한 것'이라 접힌 칸 밖에 따로 알린다 (검토자가 지나치지 않게) [0.3.0]
missing = [u for u in res["undetermined"] if u["reason"].startswith("합계 누락")]
if missing:
    st.warning(f"합계 누락 {len(missing)}건 — 구성요소는 있는데 합계 숫자가 없어 **대사를 하지 못했습니다**. "
               "아래 '판단 불가'를 펼쳐 확인하세요.")

rows = finding_rows(res["findings"])
if not rows:
    box("참고", "<b>불일치 없음.</b> 이 규칙들의 범위 안에서는 태깅 오류를 찾지 못했습니다. "
                "(공시에 오류가 없다는 뜻은 아님 — 규칙이 보지 않는 주석·재태깅은 검사 범위 밖)")
else:
    st.markdown("#### 사람이 볼 것")
    f1, f2 = st.columns(2)
    kinds = f1.multiselect("구분", ["⚠ 꼭 확인", "확인 권장", "참고"], default=["⚠ 꼭 확인", "확인 권장", "참고"])
    rules = f2.multiselect("규칙", sorted({r["규칙"] for r in rows}), placeholder="전체")
    shown = [r for r in rows if r["구분"] in kinds and (not rules or r["규칙"] in rules)]

    df = pd.DataFrame(shown)
    view = df.drop(columns=["_i", "_tone"]) if len(df) else df
    styled = view.style.apply(lambda row: [f"background-color:{COLORS[shown[row.name]['_tone']]}"] * len(row), axis=1) \
        if len(df) else view
    sel = st.dataframe(styled, hide_index=True, use_container_width=True, on_select="rerun",
                       selection_mode="single-row", key="tbl")
    picked = sel.selection.rows[0] if sel.selection.rows else 0
    st.caption("행을 누르면 아래에 근거와 확인할 일이 나옵니다.")

    if shown:
        f = res["findings"][shown[picked]["_i"]]
        t = tone(f)
        st.markdown(f"#### {esc(headline(f))}")
        box(t, f"<b>{esc(f['rule_id'])} {esc(f['rule_name'])}</b> · {esc(f['scope'])} · {esc(f['period_end'])}"
               f"{' · 모양: <b>' + esc(f['pattern']) + '</b>' if f.get('pattern') else ''}<br>{esc(f['reason'])}")
        box("사람", f"<b>사람이 확인할 것</b><br>{esc(todo(f))}")

        # 5-2: 원래 표 모양 — 회계사가 앞뒤 행과 함께 검산·판단할 수 있게
        st.markdown("**공시의 원래 표에서 보기**")
        try:
            tbls = client.tables(rep["report_id"], shown[picked]["_i"])
            tcols = st.columns(len(tbls[:2]))
            for col, t in zip(tcols, tbls[:2]):
                col.markdown(table_html(t), unsafe_allow_html=True)
            st.caption("입력값 = XBRL 에 실제로 들어간 숫자 · 화면 표시 = 괄호 설정(음수 라벨)을 반영한 모양 (점선 밑줄 행). "
                       "XBRL 은 비용·유출·감소도 양수로 입력하고 괄호는 설정으로 붙이는 게 원칙.")
        except ApiUnavailable as e:
            st.caption(f"표를 불러오지 못함: {e}")

        ev = pd.DataFrame([{
            "역할": e["role"], "계정": e.get("label") or e["concept"], "값": fmt(e["value"], e.get("unit"), e.get("concept", "")), "기간": e["period"],
            "조건(표의 행·열 단서)": ", ".join(members(e["context_id"])) or "없음 (본문)",
            "접수번호": e.get("rcept_no") or f0["rcept_no"],
        } for e in f["evidence"]])
        st.markdown("**근거 숫자**")
        st.dataframe(ev, hide_index=True, use_container_width=True)
        with st.expander("원본에서 찾기 (계정 이름·context)"):
            st.markdown(f"검사식: `{f['equation']}`")
            for e in f["evidence"]:
                st.code(f"{e['concept']}\ncontext: {e['context_id']}", language=None)

with st.expander(f"판단 불가 {len(res['undetermined'])}건 — 필요한 숫자가 없어 판단하지 않은 검사"):
    if res["undetermined"]:
        und = sorted(res["undetermined"], key=lambda u: (not u["reason"].startswith("합계 누락"), u["rule_id"]))
        grp = pd.DataFrame([{"규칙": u["rule_id"], "연결/별도": u["scope"], "기말": u["period_end"],
                             "이유": u["reason"].split(" — ")[0][:90]} for u in und])
        st.dataframe(grp.value_counts().reset_index(name="건수"), hide_index=True, use_container_width=True)
        st.caption("X09 의 판단 불가는 대부분 '전년도 공시에 같은 계정이 없음' = 해마다 다른 계정으로 태깅한 칸 (재태깅 신호)")

with st.expander("처리 기록"):
    for n in rep.get("notes", []):
        st.write("· " + n)

with st.expander("규칙 목록"):
    try:
        st.dataframe(pd.DataFrame([{"규칙": r["id"], "이름": r["name"], "등급": r["severity"],
                                    "전년도 필요": "예" if r["needs_prior_filing"] else "",
                                    "식·대상": "; ".join(r["equations"]) or f"계정 {r['concepts_count']}개"}
                                   for r in client.rules()]), hide_index=True, use_container_width=True)
    except ApiUnavailable as e:
        st.write(str(e))
