"""휴가·복무 신청 (근로자 전용, 설계서 5.2.7)

모든 유형을 근로자가 직접 신청한다: 연가·법정/약정휴가·특별휴가·병가·공가(건강검진·조합활동·예비군/민방위·
선거 등)·육아시간·출장·교육·기타.
- 사용 단위: 유형 기준표에 따라 종일 / 반가(오전·오후) / 시간 단위
  · 연차 시간 단위는 조퇴·외출·지각 중 하나를 고르고 1시간 단위, 8시간 = 1일 차감
- 사전 신청: 예정된 사용일·시간 / 사후 신청: 이미 사용한 날짜·시간 + 사후 신청 사유(필수)
- 신청일(저장 시각)과 실제 사용일을 따로 관리한다
- 자격(조합활동=근로시간면제자)·연 한도·연차 잔여를 안내하고, 최종 검사는 DB 트리거가 한다
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import streamlit as st

from core import db, rules, service
from core.ui import guard, hero, need_supabase, page_link, show_error

user = guard("my_apply")
hero("휴가·복무 신청", "사용할(또는 이미 사용한) 날짜를 입력해 신청하면 관할 관리자가 승인합니다.")
if need_supabase():
    st.stop()

today = date.today()
try:
    types = db.request_types()
    mine = db.requests_of(user.employee_id)
except Exception as e:
    show_error(e)
    st.stop()

by_code = {t["code"]: t for t in types}
code = st.selectbox("신청 유형", list(by_code), format_func=lambda c: f"{by_code[c]['category']} · {c}")
t = by_code[code]
st.caption(" · ".join(x for x in [t["description"] or "", "유급" if t["paid"] else "무급",
                                  "연차 잔여에서 차감" if t["deducts_annual"] else ""] if x))

# --- 자격 안내 ------------------------------------------------------------------
eligible = True
if t["eligibility"] == "근로시간면제자":
    try:
        designations = db.union_time_off_of(user.employee_id)
    except Exception as e:
        show_error(e)
        designations = []
    if not designations:
        eligible = False
        st.warning(f"{code}은(는) 근로시간면제자로 지정된 직원만 신청할 수 있습니다. 지정 여부는 관할 담당자에게 확인하세요.")
    else:
        d = designations[0]
        st.info(f"근로시간면제자 지정: {d['valid_from']} ~ {d['valid_to']}"
                + (f" · 연 {service.num(d['yearly_hours'])}시간" if d.get("yearly_hours") else ""))

# --- 사용 단위·사용일 -----------------------------------------------------------
modes = service.modes_for(t)
mode = st.radio("사용 단위", modes, horizontal=True) if len(modes) > 1 else modes[0]
hourly = mode == "시간 단위"
half_day = mode.split()[0] if mode.startswith(("오전", "오후")) else None

min_d, max_d = date(today.year - 1, 1, 1), date(today.year + 1, 12, 31)
default_day = today + timedelta(days=1)
start_t = end_t = None
time_kind = None
amount: Decimal | None = None       # 일(종일·반가) 또는 시간(시간 단위)
problems: list[str] = []

try:
    profile = rules.EmployeeProfile(hire_date=date.fromisoformat(user.hire_date))
except Exception:
    profile = None

if hourly:
    if t.get("time_kinds"):
        time_kind = st.radio("구분", t["time_kinds"], horizontal=True)
    c1, c2, c3 = st.columns(3)
    start = end = c1.date_input("사용일", value=default_day, min_value=min_d, max_value=max_d)
    step = 3600 if t["deducts_annual"] else 1800      # 연차는 1시간 단위
    start_t = c2.time_input("시작 시각", value=time(16, 0) if time_kind == "조퇴" else time(9, 0), step=step)
    end_t = c3.time_input("종료 시각", value=time(18, 0) if time_kind == "조퇴" else time(11, 0), step=step)
    try:
        amount = rules.hours_between(start_t, end_t)
        if amount >= service.HOURS_PER_DAY:
            problems.append(f"하루 {service.HOURS_PER_DAY}시간 이상은 종일로 신청하세요.")
        if t["deducts_annual"] and amount != amount.to_integral_value():
            problems.append("연차 시간 단위는 1시간 단위로 신청하세요.")
    except rules.LeaveRuleError as e:
        st.warning(str(e))
    if profile is not None:
        try:
            hol = {date.fromisoformat(x) for x in db.holidays(start.year)}
            if not rules.is_scheduled_workday(profile, start, hol):
                problems.append("근무일이 아닌 날입니다 (주말·공휴일).")
        except Exception as e:
            show_error(e)
else:
    c1, c2 = st.columns(2)
    start = c1.date_input("사용일" if half_day else "시작일", value=default_day, min_value=min_d, max_value=max_d)
    end = start if half_day else c2.date_input("종료일", value=start, min_value=start, max_value=max_d)
    try:
        hol = {date.fromisoformat(x) for y in {start.year, end.year} for x in db.holidays(y)}
        amount = rules.count_leave_days(profile, start, end, hol, half_day=half_day)
    except rules.LeaveRuleError as e:
        st.warning(str(e))
    except Exception as e:
        show_error(e)

place = purpose = None
if t["needs_place"]:
    c1, c2 = st.columns(2)
    place = c1.text_input("장소", max_chars=100)
    purpose = c2.text_input("목적", max_chars=200)

memo = st.text_input("메모 (선택, 200자 이내)", max_chars=200)
st.caption("사유·메모에 병명 등 건강정보나 민감한 내용을 적지 마세요.")

# --- 사전·사후 ------------------------------------------------------------------
late = start < today
late_reason = None
if late:
    st.warning("사용일이 지난 **사후 신청**입니다. 사후 신청 사유를 적어 주세요.")
    late_reason = st.text_input("사후 신청 사유 (필수, 200자 이내)", max_chars=200)

# --- 증빙 -----------------------------------------------------------------------
if t["evidence"] != "없음":
    st.info(f"증빙 {t['evidence']}: {t['evidence_hint'] or '관련 서류'}  \n"
            "증빙 파일 첨부 기능은 준비 중입니다. 필요한 증빙은 관할 담당자에게 제출하세요.")

# --- 한도·잔여 확인 -------------------------------------------------------------
if not eligible:
    problems.append("신청 자격이 없습니다.")
if amount is None:
    problems.append("사용량을 계산할 수 없습니다.")
if t["needs_place"] and not ((place or "").strip() and (purpose or "").strip()):
    problems.append("장소와 목적을 입력하세요.")
if late and not (late_reason or "").strip():
    problems.append("사후 신청 사유를 입력하세요.")

if amount is not None:
    as_days = amount / service.HOURS_PER_DAY if hourly else amount
    if hourly:
        line = f"사용 **{service.num(amount)}시간**" + (f" ({time_kind})" if time_kind else "")
    else:
        line = f"사용 **{service.num(amount)}일** (주말·공휴일 제외, 소정근로일 기준)"
    if t["deducts_annual"]:
        if hourly:
            line += f" → 연차 **{service.num(as_days)}일** 차감 ({service.HOURS_PER_DAY}시간 = 1일)"
        try:
            b = db.my_leave_balance(start.year) or {}
            avail = Decimal(str(b.get("remaining", 0))) - Decimal(str(b.get("pending", 0)))
            line += f" · {start.year}년 신청 가능 {service.days_text(avail)}"
            if as_days > avail:
                problems.append("연차 신청 가능 일수보다 많습니다.")
        except Exception as e:
            show_error(e)
    if t.get("yearly_limit") is not None:
        same = [r for r in mine if r["request_type"] == code and r["start_date"][:4] == str(start.year)
                and r["status"] in service.USED + service.PENDING]
        left = Decimal(str(t["yearly_limit"])) - sum((service.as_days(r) for r in same), Decimal(0))
        line += f" · 연 한도 {service.num(t['yearly_limit'])}일 중 남은 {service.days_text(left)}"
        if as_days > left:
            problems.append("연 한도를 넘습니다.")
    st.info(line)

for p in problems:
    st.caption(f"· {p}")

if st.button("신청하기", type="primary", width="stretch", disabled=bool(problems)):
    row = {
        "employee_id": user.employee_id, "request_type": code,
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "days": 0 if hourly else float(amount),
        "hours": float(amount) if hourly else None,
        "half_day": half_day,
        "start_time": start_t.strftime("%H:%M") if start_t else None,
        "end_time": end_t.strftime("%H:%M") if end_t else None,
        "time_kind": time_kind,
        "place": (place or "").strip() or None, "purpose": (purpose or "").strip() or None,
        "memo": (memo or "").strip() or None,
        "late_reason": (late_reason or "").strip() or None,
    }
    try:
        db.create_request(row)
    except Exception as e:
        show_error(e)
    else:
        st.success(f"{'사후 ' if late else ''}신청했습니다. 관할 관리자 승인을 기다리세요. "
                   f"(신청일 {datetime.now().strftime('%Y-%m-%d')})")
        page_link("pages/worker/requests.py", "내 신청 현황 보기", ":material/pending_actions:")
