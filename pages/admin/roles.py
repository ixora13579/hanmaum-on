"""권한관리 (관리자 전용, 설계서 4.2, 4.3, 6.3, 7.5)

- 시스템 관리자: 전체 권한 목록·거르기, 권한 부여, 회수(만료일을 지금으로), 만료일 연장
- 그 밖의 관리자: '내 권한' 목록만 (부여·회수 없음)
- 근로자 계정에는 이 메뉴가 없다 (app.py·guard)

화면은 안내용이고 최종 판단은 DB 가 한다: role_grants RLS(시스템 관리자만, 본인 권한 불가),
guard_role_grant 트리거(공무원 계정에만 부여, 부여자·부여일 고정), 제약(같은 관리자·영역·범위 하나,
본부는 해당 기관만, 만료일 > 부여일). 부여·변경은 기존 로그 트리거가 로그기록에 남긴다.

회수 방식: has_scope 가 expires_at 을 확인하므로 행을 지우지 않고 만료일을 지금으로 바꾼다.
회수 사유는 메모에 덧붙인다(로그기록에는 메모 값이 아니라 바뀐 항목 이름만 남는다).
"""

from datetime import date

import pandas as pd
import streamlit as st

from core import db
from core import roles as rl
from core.ui import guard, hero, need_supabase, show_error

user = guard("roles")
is_sysadmin = user.has_area("시스템")
hero("권한관리", "관리자 권한을 부여·회수하고 만료일을 관리합니다." if is_sysadmin
     else "내 관리자 권한(업무 영역·관리 범위·만료일)을 확인합니다.")
if need_supabase():
    st.stop()

try:
    grants = db.role_grants_list()
    orgs = {o["path"]: o for o in db.organizations()}
    officials = {o["user_id"]: o for o in db.officials_list()}
    me = db.current_user_id()
except Exception as e:
    show_error(e)
    st.stop()

# -----------------------------------------------------------------------------
# 시스템 관리자가 아니면 내 권한만
# -----------------------------------------------------------------------------
if not is_sysadmin:
    st.subheader("내 권한")
    mine = [g for g in grants if g["user_id"] == me]
    if mine:
        st.dataframe(pd.DataFrame(rl.my_rows(mine, orgs)), hide_index=True, width="stretch")
    else:
        st.info("부여된 관리자 권한이 없습니다.")
    st.caption("권한 부여·회수·만료일 변경은 시스템 관리자가 합니다. 만료된 권한은 효력이 없습니다. "
               "권한이 바뀌면 다시 로그인해야 메뉴에 반영됩니다.")
    st.stop()

# -----------------------------------------------------------------------------
# 시스템 관리자: 목록
# -----------------------------------------------------------------------------
org_paths = sorted(orgs, key=lambda p: (p.count("."), p))
org_name = lambda p: f"{orgs[p]['name']} ({p})" if p in orgs else p          # noqa: E731

c1, c2, c3 = st.columns(3)
area = c1.selectbox("영역", ["전체", *rl.AREAS])
scope = c2.selectbox("범위 기관", ["전체", *org_paths], format_func=lambda p: p if p == "전체" else org_name(p))
state = c3.selectbox("상태", ["전체", *rl.STATUSES])
view = rl.filter_grants(grants, None if area == "전체" else area, None if scope == "전체" else scope,
                        None if state == "전체" else state)
k1, k2, k3 = st.columns(3)
k1.metric("조회 결과", f"{len(view)}건")
k2.metric("만료 임박 (30일 이내)", f"{sum(1 for g in grants if rl.status(g) == '만료 임박')}건")
k3.metric("만료(회수 포함)", f"{sum(1 for g in grants if rl.status(g) == '만료')}건")
if view:
    st.dataframe(pd.DataFrame(rl.grant_rows(view, officials, orgs)), hide_index=True, width="stretch")
else:
    st.info("조건에 맞는 권한이 없습니다.")
st.caption("이름은 일부를 가립니다. 회수한 권한은 지우지 않고 '만료'로 남아 이력을 확인할 수 있습니다.")

tab_grant, tab_revoke, tab_extend = st.tabs(["권한 부여", "권한 회수", "만료일 연장"])

# -----------------------------------------------------------------------------
# 권한 부여
# -----------------------------------------------------------------------------
with tab_grant:
    st.caption("관리자(공무원) 계정에만 부여할 수 있습니다. 직원(공무직) 계정은 목록에 나오지 않습니다. "
               "자기 자신에게는 부여할 수 없습니다.")
    targets = {uid: o for uid, o in officials.items() if uid != me and o.get("status") == "재직"}
    target_uid = st.selectbox("관리자 계정", list(targets), format_func=lambda u: rl.official_label(targets[u]),
                              index=None, placeholder="관리자 계정을 선택하세요", key="rg_target")
    g1, g2 = st.columns(2)
    g_area = g1.selectbox("영역", rl.AREAS, index=None, placeholder="영역을 선택하세요", key="rg_area")
    g_scope = g2.selectbox("범위 기관", org_paths, format_func=org_name, index=None,
                           placeholder="범위 기관을 선택하세요", key="rg_scope")
    hq = g_scope == rl.HQ
    g_mode = st.radio("범위 방식", list(rl.MODE_LABEL), format_func=rl.MODE_LABEL.get, horizontal=True,
                      index=0, disabled=hq, key="rg_mode")
    if hq:
        st.caption("본부(HQ)는 '해당 기관만'으로 고정됩니다 (하위 포함이면 전 기관이 되기 때문).")
    if g_area == "시스템":
        st.warning("시스템 권한은 권한관리·로그기록 등 전체 관리 기능을 엽니다. 본부(HQ) 범위로만 부여합니다.")
    g3, g4 = st.columns(2)
    g_exp = g3.date_input("만료일 (선택)", value=None, min_value=date.today(), format="YYYY-MM-DD", key="rg_exp")
    g_memo = g4.text_input("메모 (선택)", max_chars=200, placeholder="예: 안전 업무 대행", key="rg_memo")
    target = targets.get(target_uid) if target_uid else None
    same = rl.find_same(grants, target_uid, g_area, g_scope) if target_uid and g_area and g_scope else None
    if same and rl.is_active(same):
        st.info("이미 있는 권한입니다. 만료일을 바꾸려면 [만료일 연장]을 사용하세요.")
    elif same:
        st.caption("같은 관리자·영역·범위의 만료된 권한이 있어, 부여하면 그 권한을 다시 유효하게 합니다 "
                   "(부여일은 처음 부여일로 남고 메모에 다시 부여한 날이 기록됩니다).")
    if st.button("권한 부여", type="primary", key="rg_grant"):
        problems = rl.grant_problems(target, me, g_area, g_scope, g_exp, grants)
        if not problems and same and same["scope_mode"] != rl.effective_mode(g_scope, g_mode):
            problems = ["만료된 같은 권한의 범위 방식이 다릅니다. 범위 방식을 "
                        f"'{rl.MODE_LABEL[same['scope_mode']]}'(으)로 맞춰 주세요."]
        if problems:
            for p in problems:
                st.error(p)
        else:
            mode = rl.effective_mode(g_scope, g_mode)
            try:
                if same:                                     # 회수(만료)된 같은 권한을 다시 유효하게
                    db.update_role_grant(same["id"], {
                        "expires_at": rl.expires_iso(g_exp),
                        "memo": rl.append_memo(same.get("memo"),
                                               "다시 부여" + (f": {g_memo.strip()}" if g_memo.strip() else ""))})
                    db.write_audit("권한 다시 부여", "role_grants", str(same["id"]), {"changed": ["expires_at", "memo"]})
                else:
                    db.grant_role(target_uid, g_area, g_scope, mode, rl.expires_iso(g_exp), g_memo.strip() or None)
            except Exception as e:
                show_error(e)
            else:
                st.success("권한을 부여했습니다. 받은 관리자가 다시 로그인하면 메뉴에 반영됩니다. 로그기록에 남습니다.")
                st.rerun()

# -----------------------------------------------------------------------------
# 권한 회수 (만료일을 지금으로)
# -----------------------------------------------------------------------------
active = {g["id"]: g for g in grants if rl.is_active(g) and g["user_id"] != me}
with tab_revoke:
    st.caption("회수하면 만료일이 지금으로 바뀌어 바로 효력이 없어집니다. 권한 행은 지우지 않고 '만료'로 남습니다. "
               "자기 자신의 권한은 회수할 수 없습니다.")
    r_id = st.selectbox("회수할 권한", list(active), format_func=lambda i: rl.grant_label(active[i], officials, orgs),
                        index=None, placeholder="회수할 권한을 선택하세요", key="rv_pick")
    r_reason = st.text_input("회수 사유 (필수)", max_chars=200, placeholder="회수 사유를 입력하고 Enter",
                             key="rv_reason")
    if st.button("권한 회수", type="primary", disabled=not (r_id and r_reason.strip()), key="rv_go"):
        g = active.get(r_id)
        problems = rl.revoke_problems(g, r_reason, me)
        if problems:
            for p in problems:
                st.error(p)
        else:
            try:
                db.update_role_grant(g["id"], {"expires_at": rl.now_utc().isoformat(),
                                               "memo": rl.append_memo(g.get("memo"), f"회수: {r_reason.strip()}")})
                db.write_audit("권한 회수", "role_grants", str(g["id"]), {"changed": ["expires_at", "memo"]})
            except Exception as e:
                show_error(e)
            else:
                st.success("권한을 회수했습니다. 해당 관리자의 데이터 접근은 바로 막히고, 메뉴는 다시 로그인할 때 바뀝니다.")
                st.rerun()

# -----------------------------------------------------------------------------
# 만료일 연장 (만료일만 바꿈)
# -----------------------------------------------------------------------------
with tab_extend:
    st.caption("유효한 권한의 만료일만 바꿉니다. 영역·범위를 바꾸려면 회수한 뒤 새로 부여하고, "
               "회수된(만료된) 권한을 되살리려면 [권한 부여]에서 같은 권한을 다시 부여하세요.")
    others = active
    e_id = st.selectbox("권한", list(others), format_func=lambda i: rl.grant_label(others[i], officials, orgs),
                        index=None, placeholder="만료일을 바꿀 권한을 선택하세요", key="ex_pick")
    e1, e2 = st.columns(2)
    e_none = e2.checkbox("만료일 없음", key="ex_none")
    e_date = e1.date_input("새 만료일", value=None, min_value=date.today(), format="YYYY-MM-DD",
                           disabled=e_none, key="ex_date")
    if st.button("만료일 저장", type="primary", key="ex_go"):
        g = others.get(e_id) if e_id else None
        problems = rl.extend_problems(g, e_date, e_none, me)
        if problems:
            for p in problems:
                st.error(p)
        else:
            try:
                db.update_role_grant(g["id"], {"expires_at": None if e_none else rl.expires_iso(e_date)})
                db.write_audit("권한 만료일 변경", "role_grants", str(g["id"]), {"changed": ["expires_at"]})
            except Exception as e:
                show_error(e)
            else:
                st.success("만료일을 바꿨습니다. 로그기록에 남습니다.")
                st.rerun()
