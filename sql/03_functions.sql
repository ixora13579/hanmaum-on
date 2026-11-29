-- =============================================================================
-- 한마음ON  03_functions.sql  —  트리거·업무 함수 (설계서 4.4, 5.2, 5.3, 6.3, 7.5)
-- 02_rls.sql 다음에 실행한다. create or replace / drop trigger if exists 로 다시 실행해도 된다.
--
-- 구성
--   1. 공통: updated_at 자동 갱신, 호출자 구분
--   2. 로그기록: 적재 함수(write_audit_log), 변경 자동 기록 트리거, 수정·삭제 차단
--   3. 직원: 전보·사번·계정 연결 변경은 시스템 관리자만
--   4. 연차: 잔여일수 계산, 신청 검증·상태 전이, 승인 시 사용 거래 자동 생성
--   5. 권한·공고·커뮤니티 보호 트리거
--   6. 앱에서 부르는 본인용 함수 (RPC)
--
-- RLS 를 거치지 않아야 하는 내부 처리는 security definer 로, 호출자 확인이 필요한 검사는
-- security invoker(기본값)로 만든다. 내부 함수는 API 에 노출되지 않는 app 스키마에 둔다.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. 공통
-- -----------------------------------------------------------------------------

-- updated_at 자동 갱신
create or replace function app.set_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at := now();
  return new;
end $$;

-- updated_at 컬럼이 있는 모든 테이블에 연결
do $$
declare r record;
begin
  for r in
    select c.table_name
    from information_schema.columns c
    join information_schema.tables t
      on t.table_schema = c.table_schema and t.table_name = c.table_name
    where c.table_schema = 'public' and c.column_name = 'updated_at' and t.table_type = 'BASE TABLE'
  loop
    execute format('drop trigger if exists trg_set_updated_at on public.%I', r.table_name);
    execute format('create trigger trg_set_updated_at before update on public.%I '
                   'for each row execute function app.set_updated_at()', r.table_name);
  end loop;
end $$;

-- 앱 사용자(API 요청)가 직접 실행 중인지.
-- SQL Editor(postgres)나 security definer 함수 안에서 실행되면 false → 시드·내부 처리는 검사를 건너뛴다.
create or replace function app.is_end_user()
returns boolean language sql stable as $$
  select current_user in ('authenticated', 'anon')
$$;


-- -----------------------------------------------------------------------------
-- 2. 로그기록 (audit_log)
-- -----------------------------------------------------------------------------

-- 앱이 직접 남기는 기록 (조회·다운로드·로그인 등 트리거로 잡을 수 없는 행위)
-- 행위자는 항상 현재 로그인 사용자로 기록되어 위조할 수 없다.
create or replace function public.write_audit_log(
  p_action      text,
  p_target_type text  default null,
  p_target_id   text  default null,
  p_detail      jsonb default '{}'::jsonb
)
returns bigint
language plpgsql security definer set search_path = public as $$
declare v_id bigint;
begin
  if app.app_user_id() is null then
    raise exception '로그인한 사용자만 기록할 수 있습니다';
  end if;
  if p_action is null or char_length(p_action) not between 1 and 50 then
    raise exception '행위(action)는 1~50자여야 합니다';
  end if;
  insert into public.audit_log (actor_id, action, target_type, target_id, detail)
  values (app.app_user_id(), p_action, p_target_type, p_target_id, coalesce(p_detail, '{}'::jsonb))
  returning id into v_id;
  return v_id;
end $$;

revoke all on function public.write_audit_log(text, text, text, jsonb) from public, anon;
grant execute on function public.write_audit_log(text, text, text, jsonb) to authenticated;

-- 테이블 변경 자동 기록.
-- 본문·메모·이름 등 내용은 남기지 않고, 바뀐 컬럼 목록과 주요 상태값의 전후만 남긴다.
create or replace function app.audit_row_change()
returns trigger
language plpgsql security definer set search_path = public as $$
declare
  v_new     jsonb := case when tg_op <> 'DELETE' then to_jsonb(new) end;
  v_old     jsonb := case when tg_op <> 'INSERT' then to_jsonb(old) end;
  v_row     jsonb := coalesce(v_new, v_old);
  v_changed text[];
  v_detail  jsonb := '{}'::jsonb;
  v_action  text;
  k         text;
  tracked   text[] := array[
    'status', 'org_id', 'area', 'scope_path', 'scope_mode', 'expires_at', 'hidden', 'pinned',
    'link_url', 'is_global', 'type', 'days', 'granted_days', 'transaction_type', 'reason_code',
    'start_date', 'end_date', 'retire_date', 'must_change_password', 'quota', 'value',
    'eligible_days', 'daily_rate', 'estimated_amount', 'confirmed_amount', 'paid_amount',
    'payment_status', 'max_days', 'rate_formula', 'effective_from', 'effective_to',
    'promotion_stage', 'action_type', 'due_date'
  ];
begin
  if tg_op = 'UPDATE' then
    select array_agg(n.key order by n.key) into v_changed
    from jsonb_each(v_new) n
    where n.value is distinct from v_old -> n.key and n.key <> 'updated_at';
    if v_changed is null then
      return null;                       -- 실제 변경 없음
    end if;
    v_detail := jsonb_build_object('changed', to_jsonb(v_changed));
    foreach k in array v_changed loop
      if k = any (tracked) then
        v_detail := v_detail || jsonb_build_object(k, jsonb_build_object('before', v_old -> k, 'after', v_new -> k));
      end if;
    end loop;
  else
    select coalesce(jsonb_object_agg(e.key, e.value), '{}'::jsonb) into v_detail
    from jsonb_each(v_row) e where e.key = any (tracked);
  end if;

  -- 설계서 7.5 대상 행위는 알아보기 쉬운 이름으로
  v_action := case
    when tg_table_name = 'role_grants' and tg_op = 'INSERT' then '권한 부여'
    when tg_table_name = 'role_grants' and tg_op = 'DELETE' then '권한 회수'
    when tg_table_name = 'employees' and tg_op = 'INSERT' then '직원 등록'
    when tg_table_name = 'employees' and tg_op = 'UPDATE' and 'org_id' = any (v_changed) then '전보'
    when tg_table_name = 'employees' and tg_op = 'UPDATE' and v_new ->> 'status' = '퇴직'
         and v_old ->> 'status' = '재직' then '퇴직 처리'
    when tg_table_name = 'leave_requests' and tg_op = 'UPDATE' and 'status' = any (v_changed)
         then '연차 ' || (v_new ->> 'status')
    when tg_table_name = 'leave_requests' and tg_op = 'INSERT' then '연차 신청'
    when tg_table_name = 'leave_transactions' then '연가 ' || (v_row ->> 'transaction_type')
    when tg_table_name = 'community_posts' and (v_new ->> 'hidden')::boolean then '게시글 숨김'
    when tg_table_name = 'community_posts' then '게시글 숨김 해제'
    when tg_table_name = 'notices' and tg_op = 'INSERT' then '공고 작성'
    when tg_table_name = 'notices' then '공고 수정'
    when tg_table_name = 'work_rules' then '근로조건 기준표 ' || case tg_op when 'INSERT' then '등록' when 'UPDATE' then '수정' else '삭제' end
    else case tg_op when 'INSERT' then '등록' when 'UPDATE' then '수정' else '삭제' end
  end;

  insert into public.audit_log (actor_id, action, target_type, target_id, detail)
  values (
    app.app_user_id(),
    v_action,
    tg_table_name,
    coalesce(v_row ->> 'id',
             concat_ws(':', v_row ->> 'org_id', v_row ->> 'job_type', v_row ->> 'year',
                            v_row ->> 'employee_id', v_row ->> 'training_id')),
    v_detail
  );
  return null;
end $$;

-- 자동 기록 대상 테이블 (설계서 7.5)
do $$
declare t text;
begin
  foreach t in array array[
    'organizations', 'employees', 'role_grants', 'headcount_quotas', 'work_rules',
    'leave_requests', 'leave_entitlements', 'leave_transactions',
    'leave_promotion', 'leave_promotion_history',
    'leave_compensation_rules', 'leave_compensation', 'leave_compensation_payments',
    'notices', 'safety_trainings'
  ] loop
    execute format('drop trigger if exists trg_audit on public.%I', t);
    execute format('create trigger trg_audit after insert or update or delete on public.%I '
                   'for each row execute function app.audit_row_change()', t);
  end loop;
end $$;

-- 게시글은 숨김 처리만 기록 (글 내용은 남기지 않음)
drop trigger if exists trg_audit on public.community_posts;
create trigger trg_audit after update of hidden on public.community_posts
  for each row when (old.hidden is distinct from new.hidden)
  execute function app.audit_row_change();

-- 로그기록 수정·삭제 차단 (RLS 정책이 없는 것에 더해, 소유자 권한으로도 막는다)
create or replace function app.block_audit_log_change()
returns trigger language plpgsql as $$
begin
  raise exception '로그기록은 수정하거나 삭제할 수 없습니다';
end $$;

drop trigger if exists trg_block_change on public.audit_log;
create trigger trg_block_change before update or delete on public.audit_log
  for each row execute function app.block_audit_log_change();

drop trigger if exists trg_block_truncate on public.audit_log;
create trigger trg_block_truncate before truncate on public.audit_log
  for each statement execute function app.block_audit_log_change();


-- -----------------------------------------------------------------------------
-- 3. 직원: 전보(기관 변경)·사번·계정 연결 변경은 시스템 관리자만 (설계서 4.3, 6.3)
-- -----------------------------------------------------------------------------
create or replace function app.guard_employee_change()
returns trigger language plpgsql as $$
begin
  if not app.is_end_user() then
    return new;
  end if;
  if new.org_id is distinct from old.org_id and not app.is_system_admin() then
    raise exception '전보(소속 기관 변경)는 시스템 관리자만 할 수 있습니다';
  end if;
  if (new.employee_no is distinct from old.employee_no or new.user_id is distinct from old.user_id)
     and not app.is_system_admin() then
    raise exception '사번과 로그인 계정 연결은 시스템 관리자만 바꿀 수 있습니다';
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_employee on public.employees;
create trigger trg_guard_employee before update on public.employees
  for each row execute function app.guard_employee_change();


-- -----------------------------------------------------------------------------
-- 4. 연차 (설계서 5.2, 5.2.1)
--    잔여일수 = leave_transactions 합계 (직접 덮어쓰지 않음)
--    신청 가능 일수 = 잔여일수 − 처리 대기('신청') 일수
--    연차 연도는 시작일의 연도로 본다 (과제 기준. 기준일 방식은 work_rules 로 확장)
--    사용일수(days) 계산은 앱의 core/rules.py 가 담당하고 DB 는 초과 신청만 막는다
-- -----------------------------------------------------------------------------
create or replace function app.leave_remaining(p_employee_id bigint, p_year integer)
returns numeric language sql stable security definer set search_path = public as $$
  select coalesce(sum(days), 0)
  from public.leave_transactions
  where employee_id = p_employee_id and leave_year = p_year
$$;

create or replace function app.leave_pending(p_employee_id bigint, p_year integer, p_exclude_id bigint)
returns numeric language sql stable security definer set search_path = public as $$
  select coalesce(sum(days), 0)
  from public.leave_requests
  where employee_id = p_employee_id
    and status = '신청'
    and extract(year from start_date)::int = p_year
    and (p_exclude_id is null or id <> p_exclude_id)
$$;

create or replace function app.check_leave_balance(p_employee_id bigint, p_start date, p_days numeric, p_exclude_id bigint)
returns void language plpgsql as $$
declare
  v_year  integer := extract(year from p_start)::int;
  v_avail numeric := app.leave_remaining(p_employee_id, v_year) - app.leave_pending(p_employee_id, v_year, p_exclude_id);
begin
  if p_days > v_avail then
    raise exception '잔여 연차(신청 가능 %일)보다 많이 신청할 수 없습니다', v_avail;
  end if;
end $$;

-- 신청 검증과 상태 전이 규칙
--   신청 → 취소 : 본인
--   신청 → 승인/반려 : 관리 범위 관리자 (본인 신청 제외), 처리자·처리시각 자동 기록
--   승인 → 취소 : 관리 범위 관리자 (승인 후 취소, 사용일수 되돌림)
create or replace function app.guard_leave_request()
returns trigger language plpgsql as $$
declare
  v_me bigint := app.my_employee_id();
begin
  if tg_op = 'INSERT' then
    if app.is_end_user() then
      new.status := '신청';
      new.approver_id := null;
      new.decided_at := null;
    end if;
    if new.status in ('신청', '승인') then
      perform app.check_leave_balance(new.employee_id, new.start_date, new.days, null);
    end if;
    return new;
  end if;

  -- UPDATE
  if not app.is_end_user() then
    return new;
  end if;

  if new.employee_id is distinct from old.employee_id then
    raise exception '신청자는 바꿀 수 없습니다';
  end if;

  if (new.start_date, new.end_date, new.days, new.half_day, new.memo)
     is distinct from (old.start_date, old.end_date, old.days, old.half_day, old.memo) then
    if not (old.status = '신청' and new.status = '신청' and old.employee_id = v_me) then
      raise exception '신청 내용은 승인 전에 본인만 바꿀 수 있습니다';
    end if;
    perform app.check_leave_balance(new.employee_id, new.start_date, new.days, old.id);
  end if;

  if new.status is distinct from old.status then
    if old.status = '신청' and new.status = '취소' and old.employee_id = v_me then
      null;
    elsif old.status = '신청' and new.status in ('승인', '반려') and old.employee_id is distinct from v_me then
      new.approver_id := app.app_user_id();
      new.decided_at := now();
    elsif old.status = '승인' and new.status = '취소' and old.employee_id is distinct from v_me then
      new.approver_id := app.app_user_id();
      new.decided_at := now();
    else
      raise exception '허용되지 않는 상태 변경입니다 (% → %)', old.status, new.status;
    end if;
  elsif (new.approver_id, new.decided_at) is distinct from (old.approver_id, old.decided_at) then
    raise exception '처리자·처리시각은 직접 바꿀 수 없습니다';
  end if;

  return new;
end $$;

drop trigger if exists trg_guard_leave_request on public.leave_requests;
create trigger trg_guard_leave_request before insert or update on public.leave_requests
  for each row execute function app.guard_leave_request();

-- 승인되면 '사용' 거래, 승인 후 취소되면 '취소' 거래를 자동 생성 (중복 생성 방지)
create or replace function app.leave_request_to_transaction()
returns trigger
language plpgsql security definer set search_path = public as $$
declare
  v_year integer := extract(year from new.start_date)::int;
begin
  if new.status = '승인' and (tg_op = 'INSERT' or old.status <> '승인') then
    insert into public.leave_transactions
      (employee_id, leave_year, transaction_type, days, transaction_date, source_id, created_by)
    values
      (new.employee_id, v_year, '사용', -new.days, coalesce(new.decided_at::date, current_date), new.id,
       coalesce(new.approver_id, app.app_user_id()))
    on conflict (transaction_type, source_id) where source_id is not null do nothing;
  elsif tg_op = 'UPDATE' and old.status = '승인' and new.status = '취소' then
    insert into public.leave_transactions
      (employee_id, leave_year, transaction_type, days, transaction_date, source_id, created_by)
    values
      (new.employee_id, v_year, '취소', new.days, current_date, new.id, app.app_user_id())
    on conflict (transaction_type, source_id) where source_id is not null do nothing;
  end if;
  return null;
end $$;

drop trigger if exists trg_leave_request_tx on public.leave_requests;
create trigger trg_leave_request_tx after insert or update of status on public.leave_requests
  for each row execute function app.leave_request_to_transaction();

-- 연가 발생 등록 시 '발생' 거래 자동 생성
create or replace function app.leave_entitlement_to_transaction()
returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.granted_days > 0 then
    insert into public.leave_transactions
      (employee_id, leave_year, transaction_type, days, transaction_date, source_id, created_by)
    values
      (new.employee_id, new.leave_year, '발생', new.granted_days, new.grant_date, new.id, new.created_by)
    on conflict (transaction_type, source_id) where source_id is not null do nothing;
  end if;
  return null;
end $$;

drop trigger if exists trg_leave_entitlement_tx on public.leave_entitlements;
create trigger trg_leave_entitlement_tx after insert on public.leave_entitlements
  for each row execute function app.leave_entitlement_to_transaction();


-- -----------------------------------------------------------------------------
-- 5. 권한·공고·커뮤니티 보호
-- -----------------------------------------------------------------------------

-- 권한 부여자·부여시각은 자동 기록 (위조 방지)
create or replace function app.guard_role_grant()
returns trigger language plpgsql as $$
begin
  if app.is_end_user() then
    if tg_op = 'INSERT' then
      new.granted_by := app.app_user_id();
      new.granted_at := now();
    else
      new.user_id    := old.user_id;
      new.granted_by := old.granted_by;
      new.granted_at := old.granted_at;
    end if;
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_role_grant on public.role_grants;
create trigger trg_guard_role_grant before insert or update on public.role_grants
  for each row execute function app.guard_role_grant();

-- 공고: 작성자는 로그인 사용자로 고정, 전체 공고 여부는 작성 후 바꿀 수 없음
create or replace function app.guard_notice()
returns trigger language plpgsql as $$
begin
  if app.is_end_user() then
    if tg_op = 'INSERT' then
      new.author_id := app.app_user_id();
    else
      new.author_id := old.author_id;
      if new.is_global is distinct from old.is_global then
        raise exception '전체 공고 여부는 바꿀 수 없습니다. 새 공고로 작성하세요';
      end if;
    end if;
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_notice on public.notices;
create trigger trg_guard_notice before insert or update on public.notices
  for each row execute function app.guard_notice();

-- 커뮤니티: 운영자 변경 불가, 개설자를 운영자 회원으로 자동 등록
create or replace function app.guard_community()
returns trigger language plpgsql as $$
begin
  if app.is_end_user() then
    if tg_op = 'INSERT' then
      new.owner_id := app.app_user_id();
    else
      new.owner_id := old.owner_id;
    end if;
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_community on public.communities;
create trigger trg_guard_community before insert or update on public.communities
  for each row execute function app.guard_community();

create or replace function app.community_add_owner()
returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.community_members (community_id, user_id, role, status)
  values (new.id, new.owner_id, '운영자', '승인')
  on conflict (community_id, user_id) do update set role = '운영자', status = '승인';
  return null;
end $$;

drop trigger if exists trg_community_add_owner on public.communities;
create trigger trg_community_add_owner after insert on public.communities
  for each row execute function app.community_add_owner();

-- 게시글: 내용은 작성자만, 상단 고정은 운영자만,
-- 숨김은 운영자 또는 (공개 커뮤니티의) 시스템 관리자만, 신고 수는 직접 못 바꿈
create or replace function app.guard_post_update()
returns trigger language plpgsql as $$
declare
  v_me uuid := app.app_user_id();
begin
  if not app.is_end_user() then
    return new;
  end if;
  if (new.community_id, new.author_id, new.report_count, new.created_at)
     is distinct from (old.community_id, old.author_id, old.report_count, old.created_at) then
    raise exception '변경할 수 없는 항목입니다';
  end if;
  if (new.title, new.body, new.link_url) is distinct from (old.title, old.body, old.link_url)
     and old.author_id is distinct from v_me then
    raise exception '글 내용은 작성자만 수정할 수 있습니다';
  end if;
  if new.pinned is distinct from old.pinned and not app.is_community_owner(old.community_id) then
    raise exception '상단 고정은 커뮤니티 운영자만 할 수 있습니다';
  end if;
  if new.hidden is distinct from old.hidden
     and not (app.is_community_owner(old.community_id)
              or (app.is_system_admin() and app.community_is_public(old.community_id))) then
    raise exception '숨김 처리는 커뮤니티 운영자 또는 시스템 관리자만 할 수 있습니다';
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_post on public.community_posts;
create trigger trg_guard_post before update on public.community_posts
  for each row execute function app.guard_post_update();

-- 신고 1건마다 신고 수 증가
create or replace function app.post_report_count()
returns trigger
language plpgsql security definer set search_path = public as $$
begin
  update public.community_posts set report_count = report_count + 1 where id = new.post_id;
  return null;
end $$;

drop trigger if exists trg_post_report_count on public.community_post_reports;
create trigger trg_post_report_count after insert on public.community_post_reports
  for each row execute function app.post_report_count();


-- -----------------------------------------------------------------------------
-- 6. 앱에서 부르는 본인용 함수 (supabase.rpc 로 호출)
-- -----------------------------------------------------------------------------

-- 로그인 직후 내 정보와 권한 (설계서 5.1 "내 권한·범위 표시")
create or replace function public.my_profile()
returns jsonb
language sql stable security definer set search_path = public as $$
  select jsonb_build_object(
    'employee_id',          e.id,
    'employee_no',          e.employee_no,
    'name',                 e.name,
    'org_name',             o.name,
    'org_path',             o.path,
    'job_type',             e.job_type,
    'hire_date',            e.hire_date,
    'must_change_password', e.must_change_password,
    'privacy_notice_ack',   e.privacy_notice_ack_at is not null,
    'grants', coalesce((
      select jsonb_agg(jsonb_build_object(
               'area', g.area, 'scope_path', g.scope_path,
               'scope_mode', g.scope_mode, 'expires_at', g.expires_at)
             order by g.area)
      from public.role_grants g
      where g.user_id = e.user_id and (g.expires_at is null or g.expires_at > now())
    ), '[]'::jsonb)
  )
  from public.employees e join public.organizations o on o.id = e.org_id
  where e.user_id = app.app_user_id() and e.status = '재직'
$$;

-- 내 연차 잔여 (거래 합계)와 신청 대기 일수
create or replace function public.my_leave_balance(p_year integer default extract(year from current_date)::int)
returns jsonb
language sql stable security definer set search_path = public as $$
  select case when app.my_employee_id() is null then null else
    jsonb_build_object(
      'year',      p_year,
      'remaining', app.leave_remaining(app.my_employee_id(), p_year),
      'pending',   app.leave_pending(app.my_employee_id(), p_year, null)
    ) end
$$;

-- 개인정보 처리 안내 확인 (첫 로그인)
create or replace function public.ack_privacy_notice()
returns void
language plpgsql security definer set search_path = public as $$
begin
  update public.employees set privacy_notice_ack_at = now()
  where user_id = app.app_user_id() and status = '재직';
  perform public.write_audit_log('개인정보 처리 안내 확인', 'employees', app.my_employee_id()::text);
end $$;

-- 첫 로그인 비밀번호 변경 완료 표시.
-- 비밀번호 자체는 앱이 Supabase Auth(updateUser)로 바꾼 뒤 이 함수를 부른다.
create or replace function public.complete_password_change()
returns void
language plpgsql security definer set search_path = public as $$
begin
  update public.employees set must_change_password = false
  where user_id = app.app_user_id() and status = '재직';
  perform public.write_audit_log('비밀번호 변경', 'employees', app.my_employee_id()::text);
end $$;

do $$
declare f text;
begin
  foreach f in array array[
    'public.my_profile()',
    'public.my_leave_balance(integer)',
    'public.ack_privacy_notice()',
    'public.complete_password_change()'
  ] loop
    execute format('revoke all on function %s from public, anon', f);
    execute format('grant execute on function %s to authenticated', f);
  end loop;
end $$;
