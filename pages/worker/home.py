"""근로자 홈 (설계서 9장): 내 연차 잔여, 진행 중 신청, 새 공고, 새로 발급된 증명서, 안전 정보.

근로자 전용 화면이다. 관리자 계정에는 이 페이지가 등록되지 않는다 (app.py, core.ui.guard).
현장직 기준: 홈 → '휴가·복무 신청' 한 번으로 신청 화면에 간다.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import streamlit as st

from core import apis, certificates, db, safety, service
from core.ui import card, guard, hero, page_link

user = guard("my_home")
hero(f"{user.name}님, 안녕하세요", f"{user.org_name}" + (f" · {user.job_type}" if user.job_type else ""))

page_link("pages/worker/apply.py", "휴가·복무 신청하기", ":material/edit_calendar:")

if db.session_client() is None or user.employee_id is None:
    card("내 연차 잔여", "Supabase 연결 후 표시됩니다.")
    st.stop()

year = date.today().year
col1, col2, col3 = st.columns(3)
with col1:
    try:
        b = db.my_leave_balance(year) or {}
        remaining, pending = Decimal(str(b.get("remaining", 0))), Decimal(str(b.get("pending", 0)))
        card("내 연차 잔여", f"<b style='font-size:1.6rem'>{service.days_text(remaining)}</b>"
                            f" · 승인대기 {service.days_text(pending)} · 신청 가능 {service.days_text(remaining - pending)}")
    except Exception:
        card("내 연차 잔여", "불러오지 못했습니다.")

with col2:
    try:
        mine = db.requests_of(user.employee_id, year)
        waiting = sum(1 for r in mine if r["status"] == "신청")
        cancel_req = sum(1 for r in mine if r["status"] == "취소요청")
        rejected = [r for r in mine if r["status"] == "반려"]
        card("진행 중 신청", f"<b style='font-size:1.6rem'>{waiting}건</b> 승인대기"
                            + (f" · 취소요청 {cancel_req}건" if cancel_req else "")
                            + (f" · 올해 반려 {len(rejected)}건" if rejected else ""))
        page_link("pages/worker/requests.py", "내 신청 현황 보기", ":material/pending_actions:")
    except Exception:
        card("진행 중 신청", "불러오지 못했습니다.")

with col3:
    try:
        week_ago = datetime.now(timezone.utc) - timedelta(days=7)
        fresh = [n for n in db.notices()
                 if week_ago <= datetime.fromisoformat(n["start_at"].replace("Z", "+00:00")) <= datetime.now(timezone.utc)]
        card("새 공고", f"<b style='font-size:1.6rem'>{len(fresh)}건</b> · 최근 7일")
        page_link("pages/notices.py", "공고 보기", ":material/campaign:")
    except Exception:
        card("새 공고", "불러오지 못했습니다.")

# 새로 발급된 증명서 (앱 안 알림: 발급 뒤 아직 내려받지 않았거나 방문 수령 대기인 건, 설계서 5.2.8)
try:
    fresh_certs = certificates.unseen_count(db.certificates_of(user.employee_id))
except Exception:
    fresh_certs = 0
if fresh_certs:
    card("새로 발급된 증명서", f"<b style='font-size:1.6rem'>{fresh_certs}건</b> · 내려받기 또는 방문 수령 대기")
    page_link("pages/worker/requests.py", "내 신청 현황 > 증명서 보기", ":material/workspace_premium:")

# 오늘의 안전 정보 (공공 API, 키가 없거나 실패하면 샘플 데이터 — 출처 표시)
try:
    point, _ = safety.pick_point(db.org_weather_points(), user.org_path)
    fc = apis.client().forecast(int(point["weather_nx"]), int(point["weather_ny"]))
    air = apis.client().air_quality(point["air_station"])
    note = "" if fc.is_live and air.is_live else " · 샘플(가상) 데이터"
    card("오늘의 안전 정보", f"{safety.summary_line(fc.data, air.data)}<br>"
                          f"<small>자료: {fc.provider}·{air.provider}{note}</small>")
except Exception:
    card("오늘의 안전 정보", "정보를 불러올 수 없습니다.")
page_link("pages/safety.py", "안전보건 자세히 보기", ":material/health_and_safety:")
