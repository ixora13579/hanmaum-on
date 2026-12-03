"""근로자 홈 (설계서 9장): 내 연차 잔여, 진행 중 신청, 새 공고, 안전 정보.

근로자 전용 화면이다. 관리자 계정에는 이 페이지가 등록되지 않는다 (app.py, core.ui.guard).
현장직 기준: 홈 → '휴가·복무 신청' 한 번으로 신청 화면에 간다.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import streamlit as st

from core import db, service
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

card("오늘의 안전 정보", "안전보건 화면에서 기관별 체감온도·미세먼지를 확인합니다. (공공 API 연동 단계)")
