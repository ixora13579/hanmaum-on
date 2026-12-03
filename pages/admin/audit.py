"""로그기록 (시스템 관리자 전용, 설계서 7.5)

Supabase 연결 시: DB audit_log 조회·검색 (RLS: 시스템 관리자만 조회, 수정·삭제는 트리거로 차단).
  테이블 변경은 트리거가, 로그인·로그아웃·CSV 내려받기 등은 앱이 write_audit_log() 로 남긴다.
  내용(본문·메모·이름)은 기록하지 않고 바뀐 항목과 주요 상태값만 남는다.
시연 모드: 현재 브라우저 세션 기록만 표시.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from core import audit, db
from core.ui import guard, hero

KST = ZoneInfo("Asia/Seoul")
user = guard("audit")
hero("로그기록", "로그인·조회·변경 등 주요 행위 기록입니다. 기록은 수정하거나 삭제할 수 없습니다.")

if user.role != "system_admin":
    st.error("시스템 관리자 전용 화면입니다.")
    st.stop()

if db.session_client() is None:
    st.caption("시연 모드: 현재 세션 기록만 표시합니다.")
    logs = audit.entries()
    if logs:
        st.dataframe(logs, width="stretch", hide_index=True)
    else:
        st.info("기록이 없습니다.")
    st.stop()

c1, c2, c3 = st.columns([1, 1, 2])
start_d = c1.date_input("시작일", value=date.today() - timedelta(days=7))
end_d = c2.date_input("종료일", value=date.today())
keyword = c3.text_input("행위 검색 (예: 로그인, 연차, 권한, CSV)")

since = datetime.combine(start_d, time(0, 0), KST).isoformat()
until = datetime.combine(end_d + timedelta(days=1), time(0, 0), KST).isoformat()
try:
    rows = db.audit_logs(since, until, keyword.strip() or None)
    who = db.employee_no_by_user()
except Exception as e:
    st.error(str(e) if isinstance(e, db.DataError) else "불러오지 못했습니다.")
    st.stop()

if not rows:
    st.info("조건에 맞는 기록이 없습니다.")
else:
    df = pd.DataFrame([{
        "시각": datetime.fromisoformat(r["at"].replace("Z", "+00:00")).astimezone(KST).strftime("%Y-%m-%d %H:%M:%S"),
        "행위자": who.get(r["actor_id"], "(시스템·SQL)" if not r["actor_id"] else "(알 수 없음)"),
        "행위": r["action"],
        "대상": f"{r['target_type'] or ''} {r['target_id'] or ''}".strip(),
        "내용": ", ".join(f"{k}" for k in (r.get("detail") or {}).get("changed", [])) or "",
    } for r in rows])
    st.dataframe(df, hide_index=True, width="stretch")
    st.caption(f"{len(df)}건 (최근 500건까지). '내용'은 바뀐 항목 이름만 표시합니다.")
    st.download_button(
        "CSV 내려받기", df.to_csv(index=False).encode("utf-8-sig"), file_name=f"audit_{start_d}_{end_d}.csv",
        mime="text/csv", on_click=db.write_audit,
        args=("CSV 내려받기", "audit_log", None, {"from": str(start_d), "to": str(end_d), "rows": int(len(df))}),
    )
