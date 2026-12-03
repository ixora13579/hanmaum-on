-- =============================================================================
-- 한마음ON  02_rls.sql  —  RLS 활성화와 정책 (설계서 4.3 권한 매트릭스, 6.3 RLS 규칙)
-- 01_tables.sql 다음에 실행한다. 다시 실행해도 되도록 정책은 drop 후 create 한다.
--
-- 원칙
--  * 권한은 화면이 아니라 DB 에서 막는다. 정책이 없는 동작은 모두 거부된다.
--  * 정책은 로그인 사용자(authenticated)에게만 준다. 비로그인(anon)은 아무것도 못 본다.
--  * 역할은 role_grants 로 판단한다.
--      시스템 관리자   : area '시스템', scope 'HQ' subtree
--      본부 관리자     : area '인사복무'/'소통'/'안전', scope 'HQ' self
--      1차 기관 관리자 : 같은 area, scope 'HQ.X' subtree
--      2차 기관 관리자 : 같은 area, scope 'HQ.X.X1' self
--      직원           : role_grants 없음 (본인 행만)
--  * 시스템 권한이 다른 업무 영역 권한을 자동으로 포함하지 않는다.
--    (예: 매트릭스상 시스템 관리자는 연차 승인 ✕ 이므로 '인사복무' 정책에 들어가지 않는다)
--  * 비공개 커뮤니티 조회 조건에는 관리자 권한을 전혀 쓰지 않는다 (설계서 6.3).
--
-- 아래 도우미 함수는 정책보다 먼저 있어야 하므로 이 파일 앞부분에 둔다.
-- app 스키마는 API 로 노출되지 않아 직원이 RPC 로 다른 직원 정보를 캐낼 수 없다.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 0. RLS 도우미 함수 (security definer: RLS 재귀를 피하고 필요한 값만 돌려준다)
-- -----------------------------------------------------------------------------

-- 기관 id → 기관 경로
create or replace function app.org_path(p_org_id bigint)
returns text language sql stable security definer set search_path = public as $$
  select path from public.organizations where id = p_org_id
$$;

-- 직원 id → 직원의 기관 경로
create or replace function app.employee_org_path(p_employee_id bigint)
returns text language sql stable security definer set search_path = public as $$
  select o.path
  from public.employees e join public.organizations o on o.id = e.org_id
  where e.id = p_employee_id
$$;

-- 현재 사용자의 직원 id (재직자만)
create or replace function app.my_employee_id()
returns bigint language sql stable security definer set search_path = public as $$
  select id from public.employees where user_id = app.app_user_id() and status = '재직'
$$;

-- 현재 사용자의 관리자(공무원) 계정 id (재직자만). 근로자 계정이면 null
create or replace function app.my_official_id()
returns bigint language sql stable security definer set search_path = public as $$
  select id from public.officials where user_id = app.app_user_id() and status = '재직'
$$;

-- 현재 사용자의 기관 경로 (재직 근로자 또는 재직 관리자)
create or replace function app.my_org_path()
returns text language sql stable security definer set search_path = public as $$
  select coalesce(
    (select o.path from public.employees e join public.organizations o on o.id = e.org_id
     where e.user_id = app.app_user_id() and e.status = '재직'),
    (select o.path from public.officials f join public.organizations o on o.id = f.org_id
     where f.user_id = app.app_user_id() and f.status = '재직'))
$$;

-- 경로가 관리 범위 안인지 (설계서 4.2)
--   subtree: 같거나 하위 경로 ('HQ.B' 는 'HQ.B', 'HQ.B.B1' 포함, 'HQ.BX' 는 불포함)
--   self   : 같을 때만
create or replace function app.path_in_scope(p_target text, p_scope text, p_mode text)
returns boolean language sql immutable as $$
  select p_target is not null and p_scope is not null and (
           p_target = p_scope
        or (p_mode = 'subtree' and p_target like p_scope || '.%')
  )
$$;

-- 현재 사용자가 해당 업무 영역에서 대상 기관 경로에 대한 유효 권한이 있는지 (설계서 6.3)
-- 관리자 권한은 재직 중인 관리자(공무원) 계정에서만 효력이 있다. 근로자 계정은 권한이 있어도 무시된다.
create or replace function app.has_scope(p_area text, p_target_path text)
returns boolean language sql stable security definer set search_path = public as $$
  select app.my_official_id() is not null
     and exists (
       select 1 from public.role_grants g
       where g.user_id = app.app_user_id()
         and g.area = p_area
         and (g.expires_at is null or g.expires_at > now())
         and app.path_in_scope(p_target_path, g.scope_path, g.scope_mode)
     )
$$;

-- 해당 업무 영역 권한이 하나라도 있는지 (범위 무관)
create or replace function app.has_any_scope(p_area text)
returns boolean language sql stable security definer set search_path = public as $$
  select app.my_official_id() is not null
     and exists (
       select 1 from public.role_grants g
       where g.user_id = app.app_user_id()
         and g.area = p_area
         and (g.expires_at is null or g.expires_at > now())
     )
$$;

create or replace function app.is_system_admin()
returns boolean language sql stable as $$
  select app.has_scope('시스템', 'HQ')
$$;

-- 공고: 대상 기관 중 내 기관이 있는지 (직원은 "대상 기관에 내 기관이 들어간 공고"만 본다)
create or replace function app.notice_targets_my_org(p_notice_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from public.notice_targets t
    where t.notice_id = p_notice_id and app.org_path(t.org_id) = app.my_org_path()
  )
$$;

-- 공고: 대상 기관 중 내 '소통' 관리 범위에 드는 기관이 있는지 (확인 현황 등 관리자용)
create or replace function app.notice_in_my_scope(p_notice_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from public.notice_targets t
    where t.notice_id = p_notice_id and app.has_scope('소통', app.org_path(t.org_id))
  )
$$;

-- 커뮤니티 도우미
create or replace function app.is_community_owner(p_community_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from public.communities c
    where c.id = p_community_id and c.owner_id = app.app_user_id()
  )
$$;

create or replace function app.is_community_member(p_community_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from public.community_members m
    where m.community_id = p_community_id and m.user_id = app.app_user_id() and m.status = '승인'
  )
$$;

create or replace function app.community_is_public(p_community_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.communities c where c.id = p_community_id and not c.is_private)
$$;

-- 공개 커뮤니티가 내 기관을 공개 범위에 포함하는지 (scope_org_id 하위 기관 포함)
create or replace function app.community_in_my_scope(p_community_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from public.communities c
    where c.id = p_community_id and not c.is_private
      and (c.scope_org_id is null
           or app.path_in_scope(app.my_org_path(), app.org_path(c.scope_org_id), 'subtree'))
  )
$$;

-- 커뮤니티를 읽을 수 있는지
--   공개: 공개 범위 안의 직원, 운영자·회원, 해당 기관 '소통' 관리자, 시스템 관리자
--   비공개: 운영자·승인 회원만 (관리자 권한 사용 안 함)
create or replace function app.can_read_community(p_community_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select app.is_community_owner(p_community_id)
      or app.is_community_member(p_community_id)
      or app.community_in_my_scope(p_community_id)
      or exists (
           select 1 from public.communities c
           where c.id = p_community_id and not c.is_private
             and (app.is_system_admin()
                  or app.has_scope('소통', coalesce(app.org_path(c.scope_org_id), 'HQ')))
         )
$$;

-- 커뮤니티에 글을 쓸 수 있는지 (직원 기준. 관리자 권한으로는 쓸 수 없다)
create or replace function app.can_write_community(p_community_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select app.my_employee_id() is not null and (
           app.is_community_owner(p_community_id)
        or app.is_community_member(p_community_id)
        or app.community_in_my_scope(p_community_id)
  )
$$;


-- -----------------------------------------------------------------------------
-- 1. 모든 테이블 RLS 활성화
-- -----------------------------------------------------------------------------
do $$
declare t text;
begin
  foreach t in array array[
    'organizations', 'employees', 'officials', 'role_grants', 'headcount_quotas',
    'holidays', 'work_rules', 'request_types',
    'leave_requests', 'request_history', 'union_time_off', 'certificate_requests',
    'leave_entitlements', 'leave_transactions',
    'leave_promotion', 'leave_promotion_history',
    'leave_compensation_rules', 'leave_compensation', 'leave_compensation_payments',
    'shifts', 'attendance_records',
    'notices', 'notice_targets', 'notice_reads',
    'communities', 'community_members', 'community_posts', 'community_post_reports',
    'safety_trainings', 'safety_training_completions',
    'audit_log'
  ] loop
    -- force 는 쓰지 않는다: 소유자(postgres)로 실행되는 security definer 함수·트리거·시드가 막히지 않게.
    execute format('alter table public.%I enable row level security', t);
  end loop;
end $$;

-- 테이블 권한. RLS 는 "어떤 행"만 거르고, 테이블 자체 권한(GRANT)은 따로 있어야 한다.
-- 최근 Supabase 프로젝트는 public 테이블에 자동 GRANT 를 하지 않으므로 직접 준다.
--   authenticated: 기본 DML 권한만. 실제로 무엇을 할 수 있는지는 아래 정책과 03_functions 트리거가 정한다.
--   anon: 권한 없음 (비로그인은 아무것도 못 본다. 위 원칙과 같음).
-- 정책이 없는 동작(예: audit_log 쓰기, 거래 삭제)은 GRANT 가 있어도 RLS 가 거부한다.
revoke all on all tables in schema public from anon;
grant select, insert, update, delete on all tables in schema public to authenticated;


-- -----------------------------------------------------------------------------
-- 2. 기관·공휴일·근로조건 기준표·신청 유형 기준표: 로그인 사용자 조회, 시스템 권한만 쓰기
-- -----------------------------------------------------------------------------
do $$
declare t text;
begin
  foreach t in array array['organizations', 'holidays', 'work_rules', 'request_types'] loop
    execute format('drop policy if exists %I on public.%I', t || '_select', t);
    execute format('drop policy if exists %I on public.%I', t || '_insert', t);
    execute format('drop policy if exists %I on public.%I', t || '_update', t);
    execute format('drop policy if exists %I on public.%I', t || '_delete', t);
    execute format('create policy %I on public.%I for select to authenticated using (true)', t || '_select', t);
    execute format('create policy %I on public.%I for insert to authenticated with check (app.is_system_admin())', t || '_insert', t);
    execute format('create policy %I on public.%I for update to authenticated using (app.is_system_admin()) with check (app.is_system_admin())', t || '_update', t);
    execute format('create policy %I on public.%I for delete to authenticated using (app.is_system_admin())', t || '_delete', t);
  end loop;
end $$;


-- -----------------------------------------------------------------------------
-- 3. 직원 (employees)
--    조회: 본인 행, 또는 has_scope(인사복무, 직원 기관), 또는 시스템 관리자(조회는 로그기록)
--    등록·수정: has_scope(인사복무, 직원 기관) 또는 시스템 관리자
--    전보(org_id 변경)는 시스템 관리자만 → 03_functions 의 트리거가 막는다
--    삭제: 없음 (퇴직은 status 로 비활성화)
-- -----------------------------------------------------------------------------
drop policy if exists employees_select on public.employees;
drop policy if exists employees_insert on public.employees;
drop policy if exists employees_update on public.employees;

create policy employees_select on public.employees for select to authenticated
  using (user_id = app.app_user_id()
         or app.has_scope('인사복무', app.org_path(org_id))
         or app.is_system_admin());

create policy employees_insert on public.employees for insert to authenticated
  with check (app.has_scope('인사복무', app.org_path(org_id)) or app.is_system_admin());

create policy employees_update on public.employees for update to authenticated
  using      (app.has_scope('인사복무', app.org_path(org_id)) or app.is_system_admin())
  with check (app.has_scope('인사복무', app.org_path(org_id)) or app.is_system_admin());


-- 관리자(공무원) 계정 (officials)
--    조회: 본인 행, 또는 시스템 관리자
--    등록·수정: 시스템 관리자만. 삭제 없음 (퇴직은 status)
drop policy if exists officials_select on public.officials;
drop policy if exists officials_insert on public.officials;
drop policy if exists officials_update on public.officials;

create policy officials_select on public.officials for select to authenticated
  using (user_id = app.app_user_id() or app.is_system_admin());

create policy officials_insert on public.officials for insert to authenticated
  with check (app.is_system_admin());

create policy officials_update on public.officials for update to authenticated
  using (app.is_system_admin()) with check (app.is_system_admin());


-- -----------------------------------------------------------------------------
-- 4. 관리자 권한 (role_grants)
--    조회: 본인 권한, 또는 시스템 관리자
--    부여·수정·회수: 시스템 관리자만, 단 본인 권한은 불가
-- -----------------------------------------------------------------------------
drop policy if exists role_grants_select on public.role_grants;
drop policy if exists role_grants_insert on public.role_grants;
drop policy if exists role_grants_update on public.role_grants;
drop policy if exists role_grants_delete on public.role_grants;

create policy role_grants_select on public.role_grants for select to authenticated
  using (user_id = app.app_user_id() or app.is_system_admin());

create policy role_grants_insert on public.role_grants for insert to authenticated
  with check (app.is_system_admin() and user_id <> app.app_user_id());

create policy role_grants_update on public.role_grants for update to authenticated
  using      (app.is_system_admin() and user_id <> app.app_user_id())
  with check (app.is_system_admin() and user_id <> app.app_user_id());

create policy role_grants_delete on public.role_grants for delete to authenticated
  using (app.is_system_admin() and user_id <> app.app_user_id());


-- -----------------------------------------------------------------------------
-- 5. 정원 (headcount_quotas): 관리 범위 안 관리자, 시스템 관리자. 직원은 접근 불가.
-- -----------------------------------------------------------------------------
drop policy if exists headcount_quotas_all on public.headcount_quotas;
create policy headcount_quotas_all on public.headcount_quotas for all to authenticated
  using      (app.has_scope('인사복무', app.org_path(org_id)) or app.is_system_admin())
  with check (app.has_scope('인사복무', app.org_path(org_id)) or app.is_system_admin());


-- -----------------------------------------------------------------------------
-- 6. 휴가·복무 신청 (leave_requests, 모든 신청 유형 공통. 설계서 5.2.7)
--    조회: 본인, 또는 has_scope(인사복무, 신청자 기관)
--    신청: 본인(재직 근로자)만, 상태 '신청'으로만. 관리자 계정은 employees 에 없으므로
--          본인 신청도, 근로자 대리 등록도 할 수 없다
--    본인: 승인 전 취소('신청'→'취소'), 승인 후 취소 요청('승인'→'취소요청')
--    관리자: 승인·반려, 취소요청 처리, 승인 후 취소 — has_scope(인사복무, 신청자 기관)
--    시스템 관리자: 권한 매트릭스상 승인·개인별 상세 ✕ (인사복무 권한이 없으면 행이 보이지 않음)
--    상태 전이·사유 필수·자격·한도·잔여일수 검사는 03_functions 트리거가 담당
-- -----------------------------------------------------------------------------
drop policy if exists leave_requests_select       on public.leave_requests;
drop policy if exists leave_requests_insert       on public.leave_requests;
drop policy if exists leave_requests_update_own   on public.leave_requests;
drop policy if exists leave_requests_update_admin on public.leave_requests;

create policy leave_requests_select on public.leave_requests for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy leave_requests_insert on public.leave_requests for insert to authenticated
  with check (employee_id = app.my_employee_id() and status = '신청');

create policy leave_requests_update_own on public.leave_requests for update to authenticated
  using      (employee_id = app.my_employee_id() and status in ('신청', '승인'))
  with check (employee_id = app.my_employee_id() and status in ('신청', '취소', '승인', '취소요청'));

create policy leave_requests_update_admin on public.leave_requests for update to authenticated
  using      (app.has_scope('인사복무', app.employee_org_path(employee_id))
              and employee_id is distinct from app.my_employee_id())
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id))
              and employee_id is distinct from app.my_employee_id());


-- 처리 이력: 신청을 볼 수 있는 사람만 조회 (leave_requests 의 RLS 가 그대로 적용됨)
--   추가는 트리거만, 수정·삭제 없음
drop policy if exists request_history_select on public.request_history;
create policy request_history_select on public.request_history for select to authenticated
  using (exists (select 1 from public.leave_requests r where r.id = request_id));

-- 근로시간면제자 지정: 본인 조회, 관할 '인사복무' 관리자 조회·등록·수정
drop policy if exists union_time_off_select on public.union_time_off;
drop policy if exists union_time_off_write  on public.union_time_off;
create policy union_time_off_select on public.union_time_off for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));
create policy union_time_off_write on public.union_time_off for all to authenticated
  using      (app.has_scope('인사복무', app.employee_org_path(employee_id)))
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id)));


-- 증명서 발급 신청 (재직·경력증명서, 설계서 5.2.8)
--   조회: 본인, 또는 has_scope(인사복무, 신청자 기관)   ※ 시스템 관리자는 개인별 상세 ✕
--   신청: 재직 근로자 본인만 / 취소: 본인('신청'일 때) / 발급·반려: 관할 관리자 (세부 규칙은 트리거)
drop policy if exists certificate_requests_select       on public.certificate_requests;
drop policy if exists certificate_requests_insert       on public.certificate_requests;
drop policy if exists certificate_requests_update_own   on public.certificate_requests;
drop policy if exists certificate_requests_update_admin on public.certificate_requests;
create policy certificate_requests_select on public.certificate_requests for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));
create policy certificate_requests_insert on public.certificate_requests for insert to authenticated
  with check (employee_id = app.my_employee_id() and status = '신청');
create policy certificate_requests_update_own on public.certificate_requests for update to authenticated
  using      (employee_id = app.my_employee_id() and status = '신청')
  with check (employee_id = app.my_employee_id() and status in ('신청', '취소'));
create policy certificate_requests_update_admin on public.certificate_requests for update to authenticated
  using      (app.has_scope('인사복무', app.employee_org_path(employee_id)))
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id)));


-- -----------------------------------------------------------------------------
-- 7. 연가 발생·거래 (leave_entitlements, leave_transactions)
--    조회: 본인 또는 has_scope(인사복무, 직원 기관)
--    발생 등록: 담당 권한자 (거래 '발생'은 트리거가 자동 생성)
--    거래: 사용·취소는 트리거만. 정정·이월·소멸은 담당 권한 + 사유 필수
--    수정·삭제: 없음 (거래 이력은 추가만)
-- -----------------------------------------------------------------------------
drop policy if exists leave_entitlements_select on public.leave_entitlements;
drop policy if exists leave_entitlements_insert on public.leave_entitlements;
drop policy if exists leave_transactions_select on public.leave_transactions;
drop policy if exists leave_transactions_insert on public.leave_transactions;

create policy leave_entitlements_select on public.leave_entitlements for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy leave_entitlements_insert on public.leave_entitlements for insert to authenticated
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy leave_transactions_select on public.leave_transactions for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy leave_transactions_insert on public.leave_transactions for insert to authenticated
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id))
              and transaction_type in ('정정', '이월', '소멸')
              and reason_code is not null
              and source_id is null);


-- -----------------------------------------------------------------------------
-- 8. 사용촉진 (leave_promotion, leave_promotion_history)
--    조회: 본인 관련 또는 has_scope(인사복무, 대상 기관)
--    통보·상태 변경: 담당 권한자만
--    이력: 추가만. 직원은 본인 건에 '회신'만 추가
-- -----------------------------------------------------------------------------
drop policy if exists leave_promotion_select          on public.leave_promotion;
drop policy if exists leave_promotion_insert          on public.leave_promotion;
drop policy if exists leave_promotion_update          on public.leave_promotion;
drop policy if exists leave_promotion_history_select  on public.leave_promotion_history;
drop policy if exists leave_promotion_history_insert  on public.leave_promotion_history;

create policy leave_promotion_select on public.leave_promotion for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy leave_promotion_insert on public.leave_promotion for insert to authenticated
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy leave_promotion_update on public.leave_promotion for update to authenticated
  using      (app.has_scope('인사복무', app.employee_org_path(employee_id)))
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy leave_promotion_history_select on public.leave_promotion_history for select to authenticated
  using (exists (
    select 1 from public.leave_promotion p
    where p.id = promotion_id
      and (p.employee_id = app.my_employee_id()
           or app.has_scope('인사복무', app.employee_org_path(p.employee_id)))
  ));

create policy leave_promotion_history_insert on public.leave_promotion_history for insert to authenticated
  with check (
    actor_id = app.app_user_id()
    and exists (
      select 1 from public.leave_promotion p
      where p.id = promotion_id
        and (app.has_scope('인사복무', app.employee_org_path(p.employee_id))
             or (p.employee_id = app.my_employee_id() and action_type = '회신'))
    )
  );


-- -----------------------------------------------------------------------------
-- 9. 연가보상 (설계서 5.2.3, 5.2.4)
--    기준: 인사복무·급여 담당자 조회, 급여 담당자·시스템 관리자만 변경
--    개인 산정: 본인 또는 인사복무·급여 담당자 조회, 급여 담당자만 산정·확정
--    지급내역: 본인 또는 급여 담당자 조회, 급여 담당자만 추가 (수정·삭제 없음)
-- -----------------------------------------------------------------------------
drop policy if exists leave_compensation_rules_select on public.leave_compensation_rules;
drop policy if exists leave_compensation_rules_write  on public.leave_compensation_rules;
drop policy if exists leave_compensation_select       on public.leave_compensation;
drop policy if exists leave_compensation_insert       on public.leave_compensation;
drop policy if exists leave_compensation_update       on public.leave_compensation;
drop policy if exists leave_compensation_payments_select on public.leave_compensation_payments;
drop policy if exists leave_compensation_payments_insert on public.leave_compensation_payments;

create policy leave_compensation_rules_select on public.leave_compensation_rules for select to authenticated
  using (
    app.is_system_admin()
    or (org_id is null and (app.has_any_scope('인사복무') or app.has_any_scope('급여')))
    or app.has_scope('인사복무', app.org_path(org_id))
    or app.has_scope('급여', app.org_path(org_id))
  );

create policy leave_compensation_rules_write on public.leave_compensation_rules for all to authenticated
  using      (app.is_system_admin() or (org_id is not null and app.has_scope('급여', app.org_path(org_id))))
  with check (app.is_system_admin() or (org_id is not null and app.has_scope('급여', app.org_path(org_id))));

create policy leave_compensation_select on public.leave_compensation for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id))
         or app.has_scope('급여', app.employee_org_path(employee_id)));

create policy leave_compensation_insert on public.leave_compensation for insert to authenticated
  with check (app.has_scope('급여', app.employee_org_path(employee_id)));

create policy leave_compensation_update on public.leave_compensation for update to authenticated
  using      (app.has_scope('급여', app.employee_org_path(employee_id)))
  with check (app.has_scope('급여', app.employee_org_path(employee_id)));

create policy leave_compensation_payments_select on public.leave_compensation_payments for select to authenticated
  using (exists (
    select 1 from public.leave_compensation c
    where c.id = compensation_id
      and (c.employee_id = app.my_employee_id()
           or app.has_scope('급여', app.employee_org_path(c.employee_id)))
  ));

create policy leave_compensation_payments_insert on public.leave_compensation_payments for insert to authenticated
  with check (exists (
    select 1 from public.leave_compensation c
    where c.id = compensation_id
      and app.has_scope('급여', app.employee_org_path(c.employee_id))
  ));


-- -----------------------------------------------------------------------------
-- 10. 근무표·출퇴근 (선택 기능)
--    조회: 본인 또는 has_scope(인사복무, 직원 기관)
--    근무표 작성: 담당 권한자 / 출퇴근: 본인은 QR 기록만, 담당자는 수기수정 포함
--    출퇴근 기록 수정·삭제 없음 (정정은 새 기록)
-- -----------------------------------------------------------------------------
drop policy if exists shifts_select on public.shifts;
drop policy if exists shifts_write  on public.shifts;
drop policy if exists attendance_records_select on public.attendance_records;
drop policy if exists attendance_records_insert on public.attendance_records;

create policy shifts_select on public.shifts for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy shifts_write on public.shifts for all to authenticated
  using      (app.has_scope('인사복무', app.employee_org_path(employee_id)))
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy attendance_records_select on public.attendance_records for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));

create policy attendance_records_insert on public.attendance_records for insert to authenticated
  with check (
    (employee_id = app.my_employee_id() and auth_method = 'QR'
       and app.org_path(org_id) = app.my_org_path())
    or app.has_scope('인사복무', app.employee_org_path(employee_id))
  );


-- -----------------------------------------------------------------------------
-- 11. 공고 (설계서 5.3)
--    조회: 전체 공고, 대상 기관에 내 기관 포함, 본인 작성, 대상 기관이 내 '소통' 범위, 시스템 관리자
--    작성: 전체 공고는 시스템 관리자만. 기관 공고는 '소통' 권한자 (대상 기관 범위는 notice_targets 에서 검사)
--    수정: 작성자 본인 (전체 공고는 시스템 관리자여야 함)
--    삭제: 없음 (게시 종료일로 마감)
-- -----------------------------------------------------------------------------
drop policy if exists notices_select on public.notices;
drop policy if exists notices_insert on public.notices;
drop policy if exists notices_update on public.notices;

create policy notices_select on public.notices for select to authenticated
  using (is_global
         or app.notice_targets_my_org(id)
         or author_id = app.app_user_id()
         or app.notice_in_my_scope(id)
         or app.is_system_admin());

create policy notices_insert on public.notices for insert to authenticated
  with check (
    author_id = app.app_user_id()
    and ((is_global and app.is_system_admin())
         or (not is_global and app.has_any_scope('소통')))
  );

create policy notices_update on public.notices for update to authenticated
  using      (author_id = app.app_user_id() and (not is_global or app.is_system_admin()))
  with check (author_id = app.app_user_id() and (not is_global or app.is_system_admin()));

-- 대상 기관: 조회는 로그인 사용자, 지정은 작성자가 자기 '소통' 범위 안에서만.
-- 산안위 공고는 산안위가 설치된 기관만 대상으로 지정 가능.
drop policy if exists notice_targets_select on public.notice_targets;
drop policy if exists notice_targets_insert on public.notice_targets;
drop policy if exists notice_targets_delete on public.notice_targets;

create policy notice_targets_select on public.notice_targets for select to authenticated
  using (true);

create policy notice_targets_insert on public.notice_targets for insert to authenticated
  with check (
    app.has_scope('소통', app.org_path(org_id))
    and exists (
      select 1 from public.notices n
      where n.id = notice_id and n.author_id = app.app_user_id() and not n.is_global
        and (n.type <> '산안위'
             or exists (select 1 from public.organizations o
                        where o.id = org_id and o.has_safety_committee))
    )
  );

create policy notice_targets_delete on public.notice_targets for delete to authenticated
  using (
    app.has_scope('소통', app.org_path(org_id))
    and exists (select 1 from public.notices n where n.id = notice_id and n.author_id = app.app_user_id())
  );

-- 확인 기록: 본인 추가·조회. 집계는 대상 기관 '소통' 관리자와 시스템 관리자만.
drop policy if exists notice_reads_select on public.notice_reads;
drop policy if exists notice_reads_insert on public.notice_reads;

create policy notice_reads_select on public.notice_reads for select to authenticated
  using (user_id = app.app_user_id() or app.notice_in_my_scope(notice_id) or app.is_system_admin());

create policy notice_reads_insert on public.notice_reads for insert to authenticated
  with check (user_id = app.app_user_id());


-- -----------------------------------------------------------------------------
-- 12. 커뮤니티 (설계서 4.3, 6.2, 6.3)
-- -----------------------------------------------------------------------------
drop policy if exists communities_select on public.communities;
drop policy if exists communities_insert on public.communities;
drop policy if exists communities_update on public.communities;

-- 비공개 커뮤니티는 운영자·회원에게만 보인다 (목록에서도 숨김).
-- 개설 직후(insert ... returning)에도 보이도록 함수 대신 행의 값을 직접 검사한다.
create policy communities_select on public.communities for select to authenticated
  using (
    owner_id = app.app_user_id()
    or app.is_community_member(id)
    or (not is_private and (
          scope_org_id is null
          or app.path_in_scope(app.my_org_path(), app.org_path(scope_org_id), 'subtree')
          or app.has_scope('소통', app.org_path(scope_org_id))
          or app.is_system_admin()))
  );

-- 재직 직원 누구나 개설, 개설자 = 운영자 (운영자 회원 등록은 트리거)
create policy communities_insert on public.communities for insert to authenticated
  with check (owner_id = app.app_user_id() and app.my_employee_id() is not null);

create policy communities_update on public.communities for update to authenticated
  using (owner_id = app.app_user_id()) with check (owner_id = app.app_user_id());

-- 회원: 본인과 해당 커뮤니티 운영자만 조회 (관리자도 불가)
drop policy if exists community_members_select on public.community_members;
drop policy if exists community_members_insert on public.community_members;
drop policy if exists community_members_update on public.community_members;
drop policy if exists community_members_delete on public.community_members;

create policy community_members_select on public.community_members for select to authenticated
  using (user_id = app.app_user_id() or app.is_community_owner(community_id));

-- 가입: 본인이 '회원'으로. 공개 커뮤니티(내 공개 범위)는 바로 승인, 그 외는 '신청'
create policy community_members_insert on public.community_members for insert to authenticated
  with check (
    user_id = app.app_user_id() and role = '회원' and app.my_employee_id() is not null
    and (status = '신청' or app.community_in_my_scope(community_id))
  );

-- 승인·역할 변경: 운영자만
create policy community_members_update on public.community_members for update to authenticated
  using (app.is_community_owner(community_id)) with check (app.is_community_owner(community_id));

-- 탈퇴: 본인 / 내보내기: 운영자
create policy community_members_delete on public.community_members for delete to authenticated
  using (user_id = app.app_user_id() or app.is_community_owner(community_id));

-- 게시글
drop policy if exists community_posts_select on public.community_posts;
drop policy if exists community_posts_insert on public.community_posts;
drop policy if exists community_posts_update on public.community_posts;

-- 숨김 글은 작성자·운영자·(공개 커뮤니티의) 시스템 관리자만 본다
create policy community_posts_select on public.community_posts for select to authenticated
  using (
    app.can_read_community(community_id)
    and (not hidden
         or author_id = app.app_user_id()
         or app.is_community_owner(community_id)
         or (app.is_system_admin() and app.community_is_public(community_id)))
  );

create policy community_posts_insert on public.community_posts for insert to authenticated
  with check (author_id = app.app_user_id() and app.can_write_community(community_id)
              and not hidden and report_count = 0);

-- 수정: 작성자(내용), 운영자·시스템 관리자(공개 커뮤니티 신고 글 숨김).
-- 누가 어떤 컬럼을 바꿀 수 있는지는 03_functions 트리거가 세부 검사한다.
create policy community_posts_update on public.community_posts for update to authenticated
  using (
    author_id = app.app_user_id()
    or app.is_community_owner(community_id)
    or (app.is_system_admin() and app.community_is_public(community_id))
  )
  with check (
    author_id = app.app_user_id()
    or app.is_community_owner(community_id)
    or (app.is_system_admin() and app.community_is_public(community_id))
  );

-- 신고: 읽을 수 있는 글에 본인 명의로 1회. 신고자 목록은 본인만 조회.
drop policy if exists community_post_reports_select on public.community_post_reports;
drop policy if exists community_post_reports_insert on public.community_post_reports;

create policy community_post_reports_select on public.community_post_reports for select to authenticated
  using (user_id = app.app_user_id());

create policy community_post_reports_insert on public.community_post_reports for insert to authenticated
  with check (
    user_id = app.app_user_id()
    and exists (select 1 from public.community_posts p
                where p.id = post_id and app.can_read_community(p.community_id))
  );


-- -----------------------------------------------------------------------------
-- 13. 안전교육
--    교육 조회: 대상(전체 또는 내 기관이 하위에 포함)인 직원, '안전' 관리자, 시스템 관리자
--    교육 등록·수정: 대상 기관 '안전' 관리자 (전체 대상은 시스템 관리자)
--    이수: 본인이 이수 등록, '안전' 관리자가 확인. 삭제 없음
-- -----------------------------------------------------------------------------
drop policy if exists safety_trainings_select on public.safety_trainings;
drop policy if exists safety_trainings_write  on public.safety_trainings;
drop policy if exists safety_training_completions_select on public.safety_training_completions;
drop policy if exists safety_training_completions_insert on public.safety_training_completions;
drop policy if exists safety_training_completions_update on public.safety_training_completions;

create policy safety_trainings_select on public.safety_trainings for select to authenticated
  using (
    org_id is null
    or app.path_in_scope(app.my_org_path(), app.org_path(org_id), 'subtree')
    or app.has_scope('안전', app.org_path(org_id))
    or app.is_system_admin()
  );

create policy safety_trainings_write on public.safety_trainings for all to authenticated
  using      (app.is_system_admin() or (org_id is not null and app.has_scope('안전', app.org_path(org_id))))
  with check (app.is_system_admin() or (org_id is not null and app.has_scope('안전', app.org_path(org_id))));

create policy safety_training_completions_select on public.safety_training_completions for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('안전', app.employee_org_path(employee_id))
         or app.is_system_admin());

create policy safety_training_completions_insert on public.safety_training_completions for insert to authenticated
  with check (
    (employee_id = app.my_employee_id() and confirmed_by is null)
    or app.has_scope('안전', app.employee_org_path(employee_id))
  );

create policy safety_training_completions_update on public.safety_training_completions for update to authenticated
  using      (app.has_scope('안전', app.employee_org_path(employee_id)))
  with check (app.has_scope('안전', app.employee_org_path(employee_id)));


-- -----------------------------------------------------------------------------
-- 14. 로그기록 (audit_log)
--    조회: 시스템 관리자만
--    추가: 정책 없음 → 03_functions 의 write_audit_log() 와 트리거로만 적재
--    수정·삭제: 정책 없음 + 트리거로 이중 차단
-- -----------------------------------------------------------------------------
drop policy if exists audit_log_select on public.audit_log;
create policy audit_log_select on public.audit_log for select to authenticated
  using (app.is_system_admin());
