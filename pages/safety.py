"""안전보건 (설계서 5.1 안전보건, 8장 공공 API, 9장) — 직원·관리자 공통 화면

- 기관별 체감온도 위험 단계(폭염·한파)와 미세먼지 등급, 기상특보, 긴급재난문자
- 오늘의 재해사례(TBM용), 안전보건자료 링크, 안전·산안위 공고 모아보기
- 공공 API 는 core/apis.py 가 호출한다. 인증키가 없거나 응답이 실패하면 샘플(가상) 데이터로 바꾸고
  화면 상단과 각 영역 아래에 그 사실과 출처를 표시한다. 다른 화면은 영향을 받지 않는다.
- 요청에는 기관 격자·측정소명 같은 공개 값만 쓴다 (개인 위치정보 미수집, 설계서 2장).
- 결과 캐시는 core/apis.py 의 공개 데이터 캐시만 쓰고, st.cache_* 는 쓰지 않는다 (설계서 7.3).
- 오류 화면에는 키·요청 주소·DB 내용을 보이지 않는다.
"""

from datetime import datetime, timezone

import streamlit as st

from core import apis, db, safety
from core.ui import guard, hero, page_link

user = guard("safety")
hero("안전보건", "기관별 체감온도·미세먼지·기상특보와 오늘의 재해사례를 확인합니다.")

UNAVAILABLE = "정보를 불러올 수 없습니다. 잠시 후 다시 확인하세요."

# -----------------------------------------------------------------------------
# 기관 위치 (기관 격자·측정소). 직원은 소속 기관, 관리자는 기관을 골라 볼 수 있다.
# -----------------------------------------------------------------------------
points: list[dict] = []
if db.session_client() is not None:
    try:
        points = [p for p in db.org_weather_points() if safety.point_usable(p)]
    except Exception:
        points = []

point, is_mine = safety.pick_point(points, user.org_path)
if user.is_official and points:
    by_path = {p["path"]: p for p in points}
    paths = list(by_path)
    chosen = st.selectbox("기관", paths, index=paths.index(point["path"]) if point["path"] in by_path else 0,
                          format_func=lambda p: by_path[p]["name"])
    point = by_path[chosen]
elif not is_mine:
    st.caption("기관 위치 정보를 불러오지 못해 기본 위치(본부) 기준으로 표시합니다.")

# -----------------------------------------------------------------------------
# 공공 API 호출 (실패해도 예외 없이 샘플로 바뀜)
# -----------------------------------------------------------------------------
api = apis.client()


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:          # 개인정보 가드 등 코드 오류: 내용은 보이지 않고 영역만 비운다
        return None


fc = _call(api.forecast, int(point["weather_nx"]), int(point["weather_ny"]))
air = _call(api.air_quality, point["air_station"])
warns = _call(api.weather_warnings)
msgs = _call(api.disaster_messages)
case = _call(api.today_disaster_case)
mats = _call(api.safety_materials, limit=5)

notice = safety.data_notice([fc, air, warns, msgs, case, mats])
if notice:
    kind, text = notice
    (st.warning if kind == "warning" else st.info)(text)

st.subheader(f"{point['name']} 오늘의 작업 안전")

# -----------------------------------------------------------------------------
# 체감온도·미세먼지
# -----------------------------------------------------------------------------
col1, col2 = st.columns(2)
with col1, st.container(border=True):
    st.markdown("**체감온도 · 옥외작업 위험**")
    if fc is None or not fc.data:
        st.info(UNAVAILABLE)
    else:
        f = fc.data
        risk = f.get("risk") or {}
        _, style = safety.level_style(risk.get("level"))
        getattr(st, style)(safety.risk_text(f) + f"  \n{risk.get('advice', '')}")
        m1, m2, m3 = st.columns(3)
        m1.metric("기온", f"{f['temp']:g}℃" if f.get("temp") is not None else "-")
        m2.metric("체감온도", f"{f['apparent_temp']:g}℃" if f.get("apparent_temp") is not None else "-")
        m3.metric("최저 / 최고",
                  f"{f['min_temp']:g} / {f['max_temp']:g}℃"
                  if f.get("min_temp") is not None and f.get("max_temp") is not None else "-")
        details = [x for x in [
            f"하늘 {f['sky']}" if f.get("sky") else None,
            f"강수 {f['precipitation']}" if f.get("precipitation") else None,
            f"강수확률 {f['pop']:g}%" if f.get("pop") is not None else None,
            f"습도 {f['humidity']:g}%" if f.get("humidity") is not None else None,
            f"풍속 {f['wind_ms']:g}m/s" if f.get("wind_ms") is not None else None,
        ] if x]
        st.caption(" · ".join(details))
        st.caption(safety.source_caption(fc, f"예보 시각 {f.get('forecast_time') or '-'}"))

with col2, st.container(border=True):
    st.markdown("**미세먼지**")
    if air is None or not air.data:
        st.info(UNAVAILABLE)
    else:
        a = air.data
        grade = safety.worst_air_grade(a)
        style = "error" if grade == "매우나쁨" else "warning" if grade == "나쁨" else "success"
        getattr(st, style)(safety.air_text(a) + f"  \n{safety.AIR_ADVICE.get(grade or '', '')}")
        m1, m2, m3 = st.columns(3)
        m1.metric("미세먼지(PM10)", f"{a['pm10']:g}㎍/㎥" if a.get("pm10") is not None else "-",
                  a.get("pm10_grade"), delta_color="off")
        m2.metric("초미세먼지(PM2.5)", f"{a['pm25']:g}㎍/㎥" if a.get("pm25") is not None else "-",
                  a.get("pm25_grade"), delta_color="off")
        m3.metric("오존", f"{a['o3']:g}ppm" if a.get("o3") is not None else "-",
                  a.get("o3_grade"), delta_color="off")
        st.caption(safety.source_caption(air, f"측정소 {a.get('station') or point['air_station']} · "
                                              f"측정 {a.get('data_time') or '-'}"))

# -----------------------------------------------------------------------------
# 오늘의 재해사례 (TBM)
# -----------------------------------------------------------------------------
with st.container(border=True):
    st.markdown("**오늘의 재해사례** · 작업 전 안전점검 회의(TBM)에서 함께 읽어 보세요")
    if case is None or not case.data:
        st.info(UNAVAILABLE)
    else:
        c = case.data
        st.markdown(f"**{c.get('title', '')}**" + (f" · {c['industry']}" if c.get("industry") else ""))
        if c.get("summary"):
            st.write(c["summary"])
        st.caption(safety.source_caption(case))

# -----------------------------------------------------------------------------
# 기상특보 · 긴급재난문자
# -----------------------------------------------------------------------------
col3, col4 = st.columns(2)
with col3, st.container(border=True):
    st.markdown("**기상특보** (최근 3일, 전국)")
    if warns is None:
        st.info(UNAVAILABLE)
    elif not warns.data:
        st.caption("발표된 특보가 없습니다.")
    else:
        for w in warns.data[:5]:
            st.markdown(f"- {w.get('issued_at') or ''} {w.get('title', '')}")
    if warns is not None:
        st.caption(safety.source_caption(warns))

with col4, st.container(border=True):
    st.markdown("**긴급재난문자** (최근)")
    if msgs is None:
        st.info(UNAVAILABLE)
    elif not msgs.data:
        st.caption("최근 재난문자가 없습니다.")
    else:
        for m in msgs.data[:5]:
            head = " · ".join(x for x in [m.get("sent_at"), m.get("region"), m.get("category")] if x)
            st.markdown(f"- {head}  \n  {m.get('message', '')}")
    if msgs is not None:
        st.caption(safety.source_caption(msgs, "특정인을 묘사하는 문자(실종 등)는 표시하지 않습니다"))

# -----------------------------------------------------------------------------
# 안전보건자료 (외부 링크: https 만, 이동 안내)
# -----------------------------------------------------------------------------
with st.container(border=True):
    st.markdown("**안전보건자료**")
    if mats is None or not mats.data:
        st.info(UNAVAILABLE)
    else:
        links = [x for x in mats.data if (x.get("link") or "").startswith("https://")]
        if links:
            st.caption("링크를 누르면 외부 사이트로 이동합니다. 주소를 확인한 뒤 이동하세요.")
        for x in mats.data:
            label = f"{x.get('title', '')}" + (f" ({x['category']})" if x.get("category") else "")
            if (x.get("link") or "").startswith("https://"):
                st.link_button(label, x["link"])
            else:
                st.markdown(f"- {label}")
        st.caption(safety.source_caption(mats))

# -----------------------------------------------------------------------------
# 안전·산안위 공고 모아보기 (DB, 볼 수 있는 공고는 RLS 가 정함)
# -----------------------------------------------------------------------------
if db.session_client() is not None:
    with st.container(border=True):
        st.markdown("**안전·산안위 공고**")
        try:
            now = datetime.now(timezone.utc)
            items = [n for n in db.notices()
                     if n.get("type") in ("안전", "산안위")
                     and datetime.fromisoformat(n["start_at"].replace("Z", "+00:00")) <= now
                     and not (n.get("end_at") and datetime.fromisoformat(n["end_at"].replace("Z", "+00:00")) < now)]
        except Exception:
            items = None
        if items is None:
            st.info(UNAVAILABLE)
        elif not items:
            st.caption("게시 중인 안전·산안위 공고가 없습니다.")
        else:
            for n in items[:5]:
                st.markdown(f"- [{n['type']}] {n['title']} — {n.get('display_name') or ''}")
            page_link("pages/notices.py", "공고 전체 보기", ":material/campaign:")

st.caption("체감온도 위험 단계는 기관 기준표로 바꿀 수 있는 시연 기준입니다. 실제 작업중지 판단은 기관 안전보건 지침을 따르세요.")
