"""2027년 예산 편성 증감 페이지.

'27년 편성 엑셀(정리 시트 + 팀별 시트)을 읽어
'26 운영계획 / '27 최초 요청 / '27 최종 편성을 팀별·비목별로 비교한다.
금액은 앞쪽 '정리' 시트가 아니라 팀별 로우데이터 시트에서 읽으며,
감가상각비를 포함한다(사이드바에서 제외 가능).
"""
import html
import io
import os
import re
import unicodedata

import pandas as pd
import plotly.express as px
import streamlit as st

# 엑셀 파일 찾기: 파일명에 '2027'과 '편성'이 함께 들어간 파일
PLAN_KEYWORDS = ("2027", "편성")

# 엑셀 시트명 → 대시보드 팀명
SHEET_TO_TEAM = {
    "송도공장장": "송도공장장",
    "제조팀": "제조팀",
    "송도밸리데이션팀": "밸리데이션팀",
    "송도생산지원팀": "생산지원팀",
    "송도설비관리팀": "설비관리팀",
}

COL_B, COL_Q, COL_F = "2026년 예산", "2027 최초", "2027 최종"
UP_COLOR, DOWN_COLOR = "#dc2626", "#2563eb"  # 증가 빨강 / 감소 파랑 (기존 대시보드와 동일)


def find_plan_file(files):
    # Mac에서 올린 파일명은 한글 자모가 분리된(NFD) 형태라 NFC로 맞춰서 비교
    def nfc(f):
        return unicodedata.normalize("NFC", f)
    return next((f for f in files if all(k in nfc(f) for k in PLAN_KEYWORDS) and f.endswith(".xlsx")), None)


# 주요 항목(분기별) 파일: 파일명에 '주요'와 ('비목' 또는 '항목')이 들어간 엑셀
MAJOR_SHEET = "주요항목"
QUARTERS = ["1분기", "2분기", "3분기", "4분기"]


def find_major_file(files):
    def nfc(f):
        return unicodedata.normalize("NFC", f)
    return next((f for f in files if "주요" in nfc(f) and ("비목" in nfc(f) or "항목" in nfc(f))
                 and f.endswith(".xlsx") and not f.startswith("~$")), None)


@st.cache_data
def load_major(path, mtime):
    """주요항목 시트(1행 머리글: 팀명/비목/항목/1~4분기)를 읽는다. mtime은 캐시 갱신용."""
    xl = pd.ExcelFile(path)
    sheet = MAJOR_SHEET if MAJOR_SHEET in xl.sheet_names else xl.sheet_names[0]
    df = pd.read_excel(path, sheet_name=sheet)
    df.columns = [str(c).strip() for c in df.columns]
    need = ["팀명", "비목", "항목"] + QUARTERS
    if any(c not in df.columns for c in need):
        return pd.DataFrame()
    df = df[need].copy()
    for c in ["팀명", "비목", "항목"]:
        df[c] = df[c].astype(str).str.strip().replace({"nan": ""})
    for q in QUARTERS:
        df[q] = pd.to_numeric(df[q].astype(str).str.replace(",", ""), errors="coerce").fillna(0)
    df["연간합계"] = df[QUARTERS].sum(axis=1)
    df = df[(df["팀명"] != "") & (df["항목"] != "") & (df["연간합계"] != 0)].reset_index(drop=True)
    return df


def _num(v):
    try:
        return float(v) if pd.notna(v) else 0.0
    except (TypeError, ValueError):
        return 0.0  # '#REF!' 같은 오류값


@st.cache_data
def load_plan(path, mtime):
    """팀별 시트에서 비목(대분류)과 세부 계정 금액을 읽는다. mtime은 캐시 갱신용."""
    rows = []
    xl = pd.ExcelFile(path)
    for sheet, team in SHEET_TO_TEAM.items():
        if sheet not in xl.sheet_names:
            continue
        raw = pd.read_excel(path, sheet_name=sheet, header=None)
        header = raw.iloc[3].astype(str).str.strip().tolist()
        try:
            ib, iq, i_f = header.index(COL_B), header.index(COL_Q), header.index(COL_F)
        except ValueError:
            continue
        category = None
        for r in range(4, len(raw)):
            name = raw.iat[r, 1]
            if pd.isna(name):
                continue
            name = str(name).strip()
            if name.startswith("Ⅳ"):
                continue
            b, q, f = _num(raw.iat[r, ib]), _num(raw.iat[r, iq]), _num(raw.iat[r, i_f])
            if re.match(r"^\d+\.", name):
                category = re.sub(r"^\d+\.", "", name)
                level = "비목"
            elif category is None:
                continue
            else:
                level = "세부계정"
                if b == 0 and q == 0 and f == 0:
                    continue
                name = name.replace("(제조)", "")
            rows.append(dict(팀명=team, 구분=level, 비목=category,
                             항목=category if level == "비목" else name,
                             운영계획26=b, 요청27=q, 최종27=f))
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df[(df[["운영계획26", "요청27", "최종27"]] != 0).any(axis=1)].reset_index(drop=True)
    df["전년대비"] = df["최종27"] - df["운영계획26"]
    df["요청대비"] = df["최종27"] - df["요청27"]
    return df


def _rate(base, new):
    if base == 0:
        return None if new == 0 else float("inf")
    return (new - base) / base * 100


def _fmt_signed(v):
    r = round(v)
    if r == 0:
        return "0"
    return f"▲{r:,.0f}" if r > 0 else f"▼{abs(r):,.0f}"


def _fmt_rate(v):
    if v is None or pd.isna(v):
        return "-"
    if v == float("inf"):
        return "신규"
    if round(v, 1) == 0:
        return "0.0%"
    return f"▲{v:.1f}%" if v > 0 else f"▼{abs(v):.1f}%"


def _delta(base, new):
    """st.metric용 증감률(부호가 -여야 화살표 방향이 맞음)."""
    r = _rate(base, new)
    if r is None or r == float("inf"):
        return None
    return f"{r:+.1f}%"


def _eok(v, signed=False):
    if not signed:
        return f"{v / 1e8:,.2f}억"
    return ("▲" if v > 0 else ("▼" if v < 0 else "")) + f"{abs(v) / 1e8:,.2f}억"


def _color(v):
    if isinstance(v, str):
        if v.startswith("▲") or v == "신규":
            return f"color: {UP_COLOR}; font-weight: 600"
        if v.startswith("▼"):
            return f"color: {DOWN_COLOR}; font-weight: 600"
    return ""


def _table(df, label_col, unit):
    """증감표: 금액은 단위로 나눠 표시, 증감은 ▲/▼ 표기."""
    out = pd.DataFrame({label_col: df[label_col]})
    for src, dst in (("운영계획26", "'26 운영계획"), ("요청27", "'27 요청"), ("최종27", "'27 최종")):
        out[dst] = df[src] / unit
    out["전년 대비 증감"] = (df["전년대비"] / unit).map(_fmt_signed)
    out["증감률"] = [_fmt_rate(_rate(b, f)) for b, f in zip(df["운영계획26"], df["최종27"])]
    out["요청 대비 조정"] = (df["요청대비"] / unit).map(_fmt_signed)
    return out


def _with_total(df, label_col):
    total = df[["운영계획26", "요청27", "최종27", "전년대비", "요청대비"]].sum()
    total[label_col] = "합계"
    return pd.concat([df, total.to_frame().T], ignore_index=True)


def _show(table, height=None):
    money = ["'26 운영계획", "'27 요청", "'27 최종"]
    styler = (table.style
              .format({c: "{:,.0f}" for c in money})
              .map(_color, subset=["전년 대비 증감", "증감률", "요청 대비 조정"])
              .apply(lambda r: ["font-weight: 700; background-color: #f1f5f9"] * len(r)
                     if r.iloc[0] == "합계" else [""] * len(r), axis=1))
    kwargs = dict(width="stretch", hide_index=True)
    if height:
        kwargs["height"] = height
    st.dataframe(styler, **kwargs)


def _change_chart(df, label_col, unit, unit_name):
    d = df[df["전년대비"].round() != 0].copy()
    if d.empty:
        st.info("전년 대비 변동이 있는 비목이 없습니다.")
        return
    d["증감"] = d["전년대비"] / unit
    d["구분"] = d["증감"].apply(lambda v: "증가" if v > 0 else "감소")
    d["라벨"] = d["증감"].map(_fmt_signed)
    d = d.sort_values("증감")
    fig = px.bar(d, x="증감", y=label_col, orientation="h", color="구분", text="라벨",
                 color_discrete_map={"증가": UP_COLOR, "감소": DOWN_COLOR})
    fig.update_traces(textposition="outside", cliponaxis=False)
    fig.update_layout(showlegend=False, height=max(260, 38 * len(d) + 80),
                      xaxis_title=f"전년 대비 증감 ({unit_name})", yaxis_title=None,
                      xaxis=dict(tickformat=",.0f"), margin=dict(l=10, r=60, t=10, b=10))
    st.plotly_chart(fig, width="stretch")


def _excel_bytes(df, teams):
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        cats = df[df["구분"] == "비목"]
        team_sum = cats.groupby("팀명", sort=False)[["운영계획26", "요청27", "최종27", "전년대비", "요청대비"]].sum().reindex(teams).reset_index()
        _table(_with_total(team_sum, "팀명"), "팀명", 1).to_excel(xw, sheet_name="전체요약", index=False)
        for t in teams:
            c = cats[cats["팀명"] == t].sort_values("전년대비", key=abs, ascending=False)
            _table(_with_total(c, "비목"), "비목", 1).to_excel(xw, sheet_name=t[:31], index=False)
    return buf.getvalue()


def _render_major(files, team, unit, unit_name):
    """팀별 상세 아래: 2027 주요 집행 리스트를 비목별 소계가 있는 표로 보여준다."""
    st.markdown("---")
    st.markdown(f"### 📌 {team} 2027 주요 집행 리스트")
    major_file = find_major_file(files)
    if not major_file:
        st.info("파일명에 '주요'와 '비목'(또는 '항목')이 들어간 엑셀을 깃허브에 올리면 여기에 표시됩니다.")
        return
    mj = load_major(major_file, os.path.getmtime(major_file))
    if mj.empty:
        st.warning("주요항목 시트의 머리글(팀명/비목/항목/1분기~4분기)을 확인해주세요.")
        return
    t = mj[mj["팀명"] == team]
    if t.empty:
        st.info(f"{team}은(는) 입력된 주요 항목이 없습니다.")
        return

    def amt(v):
        return f"{v / unit:,.0f}{unit_name}"

    st.markdown(f"{team}의 2027년 주요 집행 리스트는 아래와 같습니다. "
                f"(총 {len(t)}건, 연간 {amt(t['연간합계'].sum())})")

    order = t.groupby("비목", sort=False)["연간합계"].sum().sort_values(ascending=False)

    def cell(v, bold=False):
        txt = f"{v / unit:,.0f}" if round(v) else ""
        w = "font-weight:700;" if bold else ""
        return f"<td style='text-align:right; padding:7px 10px; {w}'>{txt}</td>"

    th = "padding:8px 10px; background:#1e293b; color:#fff; font-weight:700; white-space:nowrap;"
    head = (f"<tr><th style='{th} text-align:center; width:44px;'>No</th>"
            f"<th style='{th} text-align:left;'>항목</th>"
            + "".join(f"<th style='{th} text-align:right; width:92px;'>{q}</th>" for q in QUARTERS)
            + f"<th style='{th} text-align:right; width:104px;'>연간합계</th></tr>")
    rows = []
    for cat, _ in order.items():
        items = t[t["비목"] == cat].sort_values("연간합계", ascending=False)
        sub = items[QUARTERS + ["연간합계"]].sum()
        rows.append(
            "<tr style='background:#fff7ed; border-top:2px solid #fdba74;'>"
            f"<td colspan='2' style='padding:7px 10px; font-weight:700; color:#c2410c;'>■ {html.escape(cat)}"
            f" <span style='font-weight:400; color:#9a3412; font-size:13px;'>({len(items)}건)</span></td>"
            + "".join(cell(sub[c], True) for c in QUARTERS + ["연간합계"]) + "</tr>")
        for i, (_, r) in enumerate(items.iterrows(), 1):
            bg = "#ffffff" if i % 2 else "#f8fafc"
            rows.append(
                f"<tr style='background:{bg}; border-top:1px solid #e2e8f0;'>"
                f"<td style='text-align:center; padding:7px 10px; color:#94a3b8;'>{i}</td>"
                f"<td style='padding:7px 10px;'>{html.escape(r['항목'])}</td>"
                + "".join(cell(r[c]) for c in QUARTERS) + cell(r["연간합계"], True) + "</tr>")
    tot = t[QUARTERS + ["연간합계"]].sum()
    rows.append(
        "<tr style='background:#e2e8f0; border-top:2px solid #64748b;'>"
        "<td colspan='2' style='padding:8px 10px; font-weight:800;'>합계</td>"
        + "".join(cell(tot[c], True) for c in QUARTERS + ["연간합계"]) + "</tr>")
    table = ("<div style='overflow-x:auto; border:1px solid #e2e8f0; border-radius:10px;'>"
             "<table style='width:100%; border-collapse:collapse; font-size:14px;'>"
             f"<thead>{head}</thead><tbody>{''.join(rows)}</tbody></table></div>")
    st.markdown(table, unsafe_allow_html=True)
    st.caption(f"📁 {unicodedata.normalize('NFC', major_file)} · 단위: {unit_name} · 비목·항목 모두 금액 큰 순 · 빈 칸은 해당 분기 집행 없음")


def render(files):
    st.title("📋 2027년 송도캠퍼스 제조경비 예산 편성 증감")

    plan_file = find_plan_file(files)
    if not plan_file:
        st.error("❌ 파일명에 '2027'과 '편성'이 들어간 엑셀 파일이 없습니다. 깃허브에 업로드해주세요.")
        return

    df = load_plan(plan_file, os.path.getmtime(plan_file))
    if df.empty:
        st.error("엑셀에서 팀별 예산을 읽지 못했습니다. 시트 구성을 확인해주세요.")
        return

    with st.sidebar:
        st.markdown("### 💱 금액 단위")
        unit_name = st.radio("표시 단위", ["천원", "원"], horizontal=True, label_visibility="collapsed")
        st.markdown("### 🏭 감가상각비")
        include_dep = st.toggle("감가상각비 포함", value=True,
                                help="끄면 앞쪽 '정리' 시트와 같은 기준(감가상각비 제외)으로 봅니다.")
    unit = 1000 if unit_name == "천원" else 1
    if not include_dep:
        df = df[df["비목"] != "감가상각비"].reset_index(drop=True)
    dep_text = "감가상각비 포함" if include_dep else "감가상각비 제외"

    st.markdown(
        f"<div style='display:inline-block; background:#eef2ff; color:#3730a3; border:1px solid #c7d2fe;"
        f" padding:6px 14px; border-radius:20px; font-size:15px; font-weight:bold; margin-bottom:5px;'>"
        f"📁 {unicodedata.normalize('NFC', plan_file)} · 팀별 로우데이터 기준 · {dep_text} · 단위: {unit_name}</div>",
        unsafe_allow_html=True,
    )
    st.caption("전년 대비 증감 = '27 최종 − '26 운영계획 · 요청 대비 조정 = '27 최종 − '27 요청 · ▲ 증가 / ▼ 감소")
    st.markdown("---")

    teams = [t for t in SHEET_TO_TEAM.values() if t in df["팀명"].unique()]
    cats = df[df["구분"] == "비목"]

    # ---------------- 전체 요약 ----------------
    B, Q, F = cats["운영계획26"].sum(), cats["요청27"].sum(), cats["최종27"].sum()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("'26 운영계획", _eok(B))
    m2.metric("'27 최초 요청", _eok(Q))
    m3.metric("'27 최종 편성", _eok(F), f"{_delta(B, F)} (전년 대비)", delta_color="inverse")
    m4.metric("요청 대비 조정", _eok(F - Q, signed=True), f"{_delta(Q, F)} (요청 대비)", delta_color="inverse")

    st.markdown("### 🏢 전체 팀 요약")
    team_sum = (cats.groupby("팀명", sort=False)[["운영계획26", "요청27", "최종27", "전년대비", "요청대비"]]
                .sum().reindex(teams).reset_index())
    _show(_table(_with_total(team_sum, "팀명"), "팀명", unit))

    long = team_sum.melt(id_vars="팀명", value_vars=["운영계획26", "요청27", "최종27"], var_name="구분", value_name="금액")
    long["구분"] = long["구분"].map({"운영계획26": "'26 운영계획", "요청27": "'27 요청", "최종27": "'27 최종"})
    long["금액"] = long["금액"] / unit
    fig = px.bar(long, x="팀명", y="금액", color="구분", barmode="group",
                 color_discrete_sequence=["#cbd5e1", "#94a3b8", "#ff7f0e"])
    fig.update_layout(height=420, yaxis=dict(tickformat=",.0f", title=f"금액 ({unit_name})"), xaxis_title=None, legend_title=None)
    st.plotly_chart(fig, width="stretch")

    st.download_button(f"📥 증감표 엑셀로 받기 (원 단위, {dep_text})", _excel_bytes(df, teams),
                       file_name=f"2027_예산편성_증감표_{dep_text.replace(' ', '')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    # ---------------- 팀별 상세 ----------------
    st.markdown("---")
    st.markdown("### 🔍 팀별 비목 증감 내역")
    team = st.selectbox("📌 조회할 팀을 선택하세요", teams, key="plan_team")
    t_cat = cats[cats["팀명"] == team].sort_values("전년대비", key=abs, ascending=False)
    tb, tq, tf = t_cat["운영계획26"].sum(), t_cat["요청27"].sum(), t_cat["최종27"].sum()

    c1, c2, c3 = st.columns(3)
    c1.metric("'27 최종", f"{tf / unit:,.0f} {unit_name}")
    c2.metric("전년 대비", f"{_fmt_signed((tf - tb) / unit)} {unit_name}", _delta(tb, tf), delta_color="inverse")
    c3.metric("요청 대비", f"{_fmt_signed((tf - tq) / unit)} {unit_name}", _delta(tq, tf), delta_color="inverse")

    left, right = st.columns([3, 2])
    with left:
        st.markdown("#### 📋 비목별 증감표")
        _show(_table(_with_total(t_cat, "비목"), "비목", unit))
    with right:
        st.markdown("#### 📊 비목별 전년 대비 증감")
        _change_chart(t_cat, "비목", unit, unit_name)

    t_item = df[(df["팀명"] == team) & (df["구분"] == "세부계정")]
    t_item = t_item[(t_item["전년대비"].round() != 0) | (t_item["요청대비"].round() != 0)]
    with st.expander(f"📂 {team} 세부 계정 변동 내역 ({len(t_item)}건)"):
        if t_item.empty:
            st.info("변동된 세부 계정이 없습니다.")
        else:
            t_item = t_item.sort_values("전년대비", key=abs, ascending=False)
            _show(_table(t_item, "항목", unit))

    _render_major(files, team, unit, unit_name)
