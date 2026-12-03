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
    'promotion_stage', 'action_type', 'due_date', 'request_type', 'timing', 'hours', 'time_kind', 'cert_type', 'issue_no'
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
         then coalesce(v_new ->> 'request_type', '연차') || ' ' || (v_new ->> 'status')
    when tg_table_name = 'leave_requests' and tg_op = 'INSERT'
         then coalesce(v_new ->> 'request_type', '연차') || ' 신청'
    when tg_table_name = 'certificate_requests' and tg_op = 'INSERT' then (v_new ->> 'cert_type') || ' 신청'
    when tg_table_name = 'certificate_requests' and 'status' = any (v_changed)
         then (v_new ->> 'cert_type') || ' ' || (v_new ->> 'status')
    when tg_table_name = 'officials' and tg_op = 'INSERT' then '관리자 계정 등록'
    when tg_table_name = 'officials' and tg_op = 'UPDATE' and v_new ->> 'status' = '퇴직'
         and v_old ->> 'status' = '재직' then '관리자 계정 비활성화'
    when tg_table_name = 'union_time_off'
         then '근로시간면제자 ' || case tg_op when 'INSERT' then '지정' when 'UPDATE' then '수정' else '해제' end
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
    'organizations', 'employees', 'officials', 'role_grants', 'headcount_quotas', 'work_rules',
    'request_types', 'union_time_off', 'certificate_requests',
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

-- 한 로그인 계정은 근로자(employees)와 관리자(officials) 중 한 곳에만 연결 (화면·권한 완전 분리)
create or replace function app.guard_account_link()
returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.user_id is null then
    return new;
  end if;
  if tg_table_name = 'employees'
     and exists (select 1 from public.officials where user_id = new.user_id) then
    raise exception '관리자 계정은 근로자 명부에 연결할 수 없습니다';
  end if;
  if tg_table_name = 'officials'
     and exists (select 1 from public.employees where user_id = new.user_id) then
    raise exception '근로자 계정은 관리자 계정으로 연결할 수 없습니다';
  end if;
  return new;
end $$;

drop trigger if exists trg_account_link on public.employees;
create trigger trg_account_link before insert or update of user_id on public.employees
  for each row execute function app.guard_account_link();
drop trigger if exists trg_account_link on public.officials;
create trigger trg_account_link before insert or update of user_id on public.officials
  for each row execute function app.guard_account_link();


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

-- 처리 대기 일수: 연차를 차감하는 유형('연차')의 '신청' 건만
create or replace function app.leave_pending(p_employee_id bigint, p_year integer, p_exclude_id bigint)
returns numeric language sql stable security definer set search_path = public as $$
  select coalesce(sum(r.days), 0)
  from public.leave_requests r join public.request_types t on t.code = r.request_type
  where r.employee_id = p_employee_id
    and t.deducts_annual
    and r.status = '신청'
    and extract(year from r.start_date)::int = p_year
    and (p_exclude_id is null or r.id <> p_exclude_id)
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

-- 한국 시각 기준 오늘 (사전·사후 판정용. DB 서버 시간대와 무관하게)
create or replace function app.today_kst()
returns date language sql stable as $$
  select (now() at time zone 'Asia/Seoul')::date
$$;

-- 하루 소정근로시간 (시간 단위 연차 환산: 이 시간 = 1일). 근로조건 기준표 hours_per_day, 없으면 8
create or replace function app.hours_per_day()
returns numeric language sql stable security definer set search_path = public as $$
  select coalesce((select (value #>> '{}')::numeric from public.work_rules
                   where key = 'hours_per_day' and org_id is null and effective_from <= current_date
                   order by effective_from desc limit 1), 8)
$$;

-- 신청 내용 검증 (설계서 5.2.7): 유형·단위·반일·장소/목적·자격·연 한도·사전/사후·연차 잔여
-- 값을 정리한 행을 돌려준다. 앱 사용자의 신청과 승인 전 수정 때 호출된다.
create or replace function app.validate_request(r public.leave_requests, p_exclude_id bigint)
returns public.leave_requests
language plpgsql security definer set search_path = public as $$
declare
  t       public.request_types;
  v_year  integer := extract(year from r.start_date)::int;
  v_hpd   numeric := app.hours_per_day();
  v_used  numeric;
  v_days  numeric;   -- 이번 신청의 일 환산량 (연 한도 비교용)
  v_hours numeric;   -- 이번 신청의 시간 환산량 (근로시간면제 한도 비교용)
  v_cap   numeric;
begin
  select * into t from public.request_types where code = r.request_type;
  if not found or not t.is_active then
    raise exception '사용할 수 없는 신청 유형입니다';
  end if;

  if coalesce(r.hours, 0) > 0 then
    -- 시간 단위 (연차: 조퇴·외출·지각, 1시간 단위, hours_per_day 시간 = 1일 차감)
    if not t.allow_hours then
      raise exception '%은(는) 시간 단위로 신청할 수 없습니다', t.code;
    end if;
    if r.start_time is null or r.end_time is null then
      raise exception '시간 단위 신청은 시작·종료 시각을 입력하세요';
    end if;
    if r.start_date <> r.end_date then
      raise exception '시간 단위 신청은 하루씩 신청하세요';
    end if;
    if r.hours > extract(epoch from (r.end_time - r.start_time)) / 3600 or r.hours >= v_hpd then
      raise exception '사용 시간을 확인하세요 (하루 %시간 미만, 종료 시각 − 시작 시각 이내)', v_hpd;
    end if;
    if t.deducts_annual and r.hours <> trunc(r.hours) then
      raise exception '연차 시간 단위는 1시간 단위로 신청하세요';
    end if;
    if t.time_kinds is not null then
      if r.time_kind is null or not (r.time_kind = any (t.time_kinds)) then
        raise exception '시간 단위 구분(%)을 선택하세요', array_to_string(t.time_kinds, '·');
      end if;
    else
      r.time_kind := null;
    end if;
    r.half_day := null;
    r.days := case when t.deducts_annual then round(r.hours / v_hpd, 3) else 0 end;
    v_days := r.hours / v_hpd;
    v_hours := r.hours;
  else
    -- 일 단위 (종일 또는 반가 오전·오후)
    r.hours := null; r.start_time := null; r.end_time := null; r.time_kind := null;
    if coalesce(r.days, 0) <= 0 then
      raise exception '사용 일수를 확인하세요';
    end if;
    if r.half_day is not null and not t.allow_half_day then
      raise exception '%은(는) 반가(오전·오후)로 신청할 수 없습니다', t.code;
    end if;
    if r.half_day is null and not t.allow_full_day then
      raise exception '%은(는) 시간 단위로만 신청할 수 있습니다', t.code;
    end if;
    v_days := r.days;
    v_hours := r.days * v_hpd;
  end if;

  if t.needs_place then
    if coalesce(trim(r.place), '') = '' or coalesce(trim(r.purpose), '') = '' then
      raise exception '%은(는) 장소와 목적을 입력하세요', t.code;
    end if;
  else
    r.place := null; r.purpose := null;
  end if;

  -- 조합활동: 근로시간면제자로 지정된 기간 안에서만, 지정된 연 시간 이내 (일 단위는 hours_per_day 시간으로 환산)
  if t.eligibility = '근로시간면제자' then
    select u.yearly_hours into v_cap
    from public.union_time_off u
    where u.employee_id = r.employee_id and r.start_date between u.valid_from and u.valid_to
    order by u.valid_from desc limit 1;
    if not found then
      raise exception '%은(는) 근로시간면제자로 지정된 기간에만 신청할 수 있습니다', t.code;
    end if;
    if v_cap is not null then
      select coalesce(sum(case when hours > 0 then hours else days * v_hpd end), 0) into v_used
      from public.leave_requests
      where employee_id = r.employee_id and request_type = r.request_type
        and status in ('신청', '승인', '취소요청') and extract(year from start_date)::int = v_year
        and (p_exclude_id is null or id <> p_exclude_id);
      if v_used + v_hours > v_cap then
        raise exception '근로시간면제 한도(연 %시간)를 넘습니다. 이미 사용·신청 %시간', v_cap, v_used;
      end if;
    end if;
  end if;

  -- 유형별 연 한도 (일 기준. 승인·대기·취소요청 합계, 시간 단위는 일로 환산)
  if t.yearly_limit is not null then
    select coalesce(sum(case when hours > 0 then hours / v_hpd else days end), 0) into v_used
    from public.leave_requests
    where employee_id = r.employee_id and request_type = r.request_type
      and status in ('신청', '승인', '취소요청') and extract(year from start_date)::int = v_year
      and (p_exclude_id is null or id <> p_exclude_id);
    if v_used + v_days > t.yearly_limit then
      raise exception '% 연 한도(%일)를 넘습니다. 이미 사용·신청 %일',
        t.code, t.yearly_limit, round(v_used, 2);
    end if;
  end if;

  -- 사전·사후 신청: 사용일이 오늘보다 앞이면 사후 신청, 사유 필수
  r.timing := case when r.start_date < app.today_kst() then '사후' else '사전' end;
  if r.timing = '사후' then
    if coalesce(trim(r.late_reason), '') = '' then
      raise exception '사후 신청은 사후 신청 사유를 입력하세요';
    end if;
  else
    r.late_reason := null;
  end if;

  if t.deducts_annual then
    perform app.check_leave_balance(r.employee_id, r.start_date, r.days, p_exclude_id);
  end if;
  return r;
end $$;

-- 신청 검증과 상태 전이 규칙 (설계서 5.2.7)
--   근로자 본인 : 신청 → 취소 (승인 전 취소, 사유 선택)
--                 승인 → 취소요청 (승인 후 취소 요청, 사유 필수)
--   관리자      : 신청 → 승인 / 반려 (반려 사유 필수)
--   (관할 범위)   취소요청 → 승인취소 (차감 복구) / 승인 (취소요청 반려, 사유 필수)
--                 승인 → 승인취소 (관리자 직접, 사유 필수)
--   처리자·처리시각·요청시각은 자동 기록되고 직접 바꿀 수 없다. 본인 신청은 본인이 처리할 수 없다.
create or replace function app.guard_leave_request()
returns trigger language plpgsql as $$
declare
  v_me      bigint  := app.my_employee_id();
  v_owner   boolean;
  v_content boolean;
begin
  if tg_op = 'INSERT' then
    if app.is_end_user() then
      new.status := '신청';
      new.approver_id := null;
      new.decided_at := null;
      new.decision_reason := null;
      new.cancel_reason := null;
      new.cancel_requested_at := null;
      new := app.validate_request(new, null);
    elsif new.status in ('신청', '승인')
          and exists (select 1 from public.request_types t where t.code = new.request_type and t.deducts_annual) then
      perform app.check_leave_balance(new.employee_id, new.start_date, new.days, null);
    end if;
    return new;
  end if;

  -- UPDATE (SQL Editor·내부 처리는 검사 생략)
  if not app.is_end_user() then
    return new;
  end if;

  if (new.employee_id, new.request_type) is distinct from (old.employee_id, old.request_type) then
    raise exception '신청자와 신청 유형은 바꿀 수 없습니다';
  end if;
  v_owner := v_me is not null and old.employee_id = v_me;

  v_content := (new.start_date, new.end_date, new.days, new.hours, new.half_day, new.memo,
                new.start_time, new.end_time, new.time_kind, new.place, new.purpose, new.late_reason)
     is distinct from (old.start_date, old.end_date, old.days, old.hours, old.half_day, old.memo,
                       old.start_time, old.end_time, old.time_kind, old.place, old.purpose, old.late_reason);
  if v_content then
    if not (old.status = '신청' and new.status = '신청' and v_owner) then
      raise exception '신청 내용은 승인 전에 본인만 바꿀 수 있습니다';
    end if;
    new := app.validate_request(new, old.id);
  elsif new.timing is distinct from old.timing then
    raise exception '사전·사후 구분은 직접 바꿀 수 없습니다';
  end if;

  if new.status is not distinct from old.status then
    if (new.approver_id, new.decided_at, new.decision_reason, new.cancel_reason, new.cancel_requested_at)
       is distinct from (old.approver_id, old.decided_at, old.decision_reason, old.cancel_reason, old.cancel_requested_at) then
      raise exception '처리 정보는 직접 바꿀 수 없습니다';
    end if;
    return new;
  end if;

  if v_owner then
    -- 근로자 본인 처리: 처리자 정보와 관리자 사유는 그대로 둔다
    new.approver_id := old.approver_id;
    new.decided_at := old.decided_at;
    new.decision_reason := old.decision_reason;
    new.cancel_reason := nullif(trim(new.cancel_reason), '');
    if old.status = '신청' and new.status = '취소' then
      new.cancel_requested_at := old.cancel_requested_at;
    elsif old.status = '승인' and new.status = '취소요청' then
      if new.cancel_reason is null then
        raise exception '승인 후 취소 요청은 사유를 입력하세요';
      end if;
      new.cancel_requested_at := now();
    else
      raise exception '허용되지 않는 상태 변경입니다 (% → %)', old.status, new.status;
    end if;
    return new;
  end if;

  -- 관리자 처리 (RLS 가 관할 '인사복무' 범위를 이미 확인함)
  if app.my_official_id() is null then
    raise exception '관리자만 처리할 수 있습니다';
  end if;
  new.cancel_reason := old.cancel_reason;
  new.cancel_requested_at := old.cancel_requested_at;
  new.decision_reason := nullif(trim(new.decision_reason), '');
  if (old.status, new.status) not in (('신청', '승인'), ('신청', '반려'), ('취소요청', '승인취소'),
                                      ('취소요청', '승인'), ('승인', '승인취소')) then
    raise exception '허용되지 않는 상태 변경입니다 (% → %)', old.status, new.status;
  end if;
  if (old.status, new.status) in (('신청', '반려'), ('취소요청', '승인'), ('승인', '승인취소'))
     and new.decision_reason is null then
    raise exception '처리 사유를 입력하세요 (% → %)', old.status, new.status;
  end if;
  new.approver_id := app.app_user_id();
  new.decided_at := now();
  return new;
end $$;

drop trigger if exists trg_guard_leave_request on public.leave_requests;
create trigger trg_guard_leave_request before insert or update on public.leave_requests
  for each row execute function app.guard_leave_request();

-- 연차를 차감하는 유형만: 승인되면 '사용' 거래, 승인 후 취소되면 '취소' 거래 (중복 생성 방지)
-- 취소요청 상태는 아직 승인이 유지되므로 차감도 유지된다.
create or replace function app.leave_request_to_transaction()
returns trigger
language plpgsql security definer set search_path = public as $$
declare
  v_year integer := extract(year from new.start_date)::int;
begin
  if not exists (select 1 from public.request_types t where t.code = new.request_type and t.deducts_annual) then
    return null;
  end if;
  if new.status = '승인' and (tg_op = 'INSERT' or old.status not in ('승인', '취소요청')) then
    insert into public.leave_transactions
      (employee_id, leave_year, transaction_type, days, transaction_date, source_id, created_by)
    values
      (new.employee_id, v_year, '사용', -new.days, coalesce(new.decided_at::date, current_date), new.id,
       coalesce(new.approver_id, app.app_user_id()))
    on conflict (transaction_type, source_id) where source_id is not null do nothing;
  elsif tg_op = 'UPDATE' and old.status in ('승인', '취소요청') and new.status in ('승인취소', '취소') then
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

-- 처리 이력 적재: 누가(근로자·관리자·시스템), 언제, 어떤 사유로 상태를 바꿨는지
create or replace function app.request_to_history()
returns trigger
language plpgsql security definer set search_path = public as $$
declare
  v_uid uuid := app.app_user_id();
begin
  if tg_op = 'UPDATE' and old.status is not distinct from new.status then
    return null;
  end if;
  insert into public.request_history (request_id, from_status, to_status, actor_id, actor_kind, reason)
  values (
    new.id,
    case when tg_op = 'UPDATE' then old.status end,
    new.status,
    v_uid,
    case when v_uid is null then '시스템'
         when new.employee_id = app.my_employee_id() then '근로자'
         else '관리자' end,
    case when new.status in ('취소', '취소요청') then new.cancel_reason
         when new.status = '신청' then case when new.timing = '사후' then '사후 신청: ' || new.late_reason end
         else new.decision_reason end
  );
  return null;
end $$;

drop trigger if exists trg_request_history on public.leave_requests;
create trigger trg_request_history after insert or update of status on public.leave_requests
  for each row execute function app.request_to_history();

create or replace function app.block_history_change()
returns trigger language plpgsql as $$
begin
  raise exception '처리 이력은 수정하거나 삭제할 수 없습니다';
end $$;

drop trigger if exists trg_block_change on public.request_history;
create trigger trg_block_change before update or delete on public.request_history
  for each row execute function app.block_history_change();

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
-- 4-1. 증명서 발급 신청 (설계서 5.2.8)
--   근로자 본인 : 신청(상태 '신청' 고정) → 취소
--   관할 관리자 : 신청 → 발급 (발급번호·발급자·발급시각 자동) / 반려 (사유 필수)
--   신청 내용과 발급 정보는 직접 바꿀 수 없다. 본인 신청은 본인이 발급할 수 없다.
-- -----------------------------------------------------------------------------
create or replace function app.guard_certificate_request()
returns trigger language plpgsql as $$
declare
  v_owner boolean;
begin
  if tg_op = 'INSERT' then
    if app.is_end_user() then
      new.status := '신청';
      new.issue_no := null; new.issued_by := null; new.issued_at := null; new.decision_reason := null;
    end if;
    return new;
  end if;
  if not app.is_end_user() then
    return new;
  end if;
  if (new.employee_id, new.cert_type, new.purpose, new.submit_to, new.copies, new.created_at)
     is distinct from (old.employee_id, old.cert_type, old.purpose, old.submit_to, old.copies, old.created_at) then
    raise exception '증명서 신청 내용은 바꿀 수 없습니다. 취소 후 다시 신청하세요';
  end if;
  if new.status is not distinct from old.status then
    if (new.issue_no, new.issued_by, new.issued_at, new.decision_reason)
       is distinct from (old.issue_no, old.issued_by, old.issued_at, old.decision_reason) then
      raise exception '발급 정보는 직접 바꿀 수 없습니다';
    end if;
    return new;
  end if;

  v_owner := app.my_employee_id() is not null and old.employee_id = app.my_employee_id();
  if v_owner and old.status = '신청' and new.status = '취소' then
    new.issue_no := null; new.issued_by := null; new.issued_at := null;
    new.decision_reason := old.decision_reason;
    return new;
  end if;
  if v_owner or app.my_official_id() is null then
    raise exception '허용되지 않는 상태 변경입니다 (% → %)', old.status, new.status;
  end if;
  new.decision_reason := nullif(trim(new.decision_reason), '');
  if old.status = '신청' and new.status = '발급' then
    new.issue_no := 'HM-' || extract(year from app.today_kst())::int || '-' || lpad(old.id::text, 6, '0');
    new.issued_by := app.app_user_id();
    new.issued_at := now();
  elsif old.status = '신청' and new.status = '반려' then
    if new.decision_reason is null then
      raise exception '반려 사유를 입력하세요';
    end if;
    new.issue_no := null;
    new.issued_by := app.app_user_id();
    new.issued_at := now();
  else
    raise exception '허용되지 않는 상태 변경입니다 (% → %)', old.status, new.status;
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_certificate on public.certificate_requests;
create trigger trg_guard_certificate before insert or update on public.certificate_requests
  for each row execute function app.guard_certificate_request();

-- -----------------------------------------------------------------------------
-- 5. 권한·공고·커뮤니티 보호
-- -----------------------------------------------------------------------------

-- 권한 부여자·부여시각은 자동 기록 (위조 방지)
create or replace function app.guard_role_grant()
returns trigger language plpgsql as $$
begin
  -- 관리자 권한은 재직 중인 관리자(공무원) 계정에만 (근로자 계정에는 부여 불가)
  if tg_op = 'INSERT' and not exists (
       select 1 from public.officials f where f.user_id = new.user_id and f.status = '재직') then
    raise exception '관리자 권한은 관리자(공무원) 계정에만 부여할 수 있습니다';
  end if;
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
--   account_type 'worker'  : 근로자(공무직, employees). 관리자 권한은 돌려주지 않는다 (효력도 없음)
--   account_type 'official': 관리자(공무원, officials). 연가 정보 없음 (employee_id null)
--   재직자가 아니거나 어느 쪽에도 연결되지 않은 계정은 null → 로그인 불가
create or replace function public.my_profile()
returns jsonb
language sql stable security definer set search_path = public as $$
  select coalesce(
    (select jsonb_build_object(
       'account_type',         'worker',
       'employee_id',          e.id,
       'employee_no',          e.employee_no,
       'name',                 e.name,
       'org_name',             o.name,
       'org_path',             o.path,
       'job_type',             e.job_type,
       'hire_date',            e.hire_date,
       'must_change_password', e.must_change_password,
       'privacy_notice_ack',   e.privacy_notice_ack_at is not null,
       'grants',               '[]'::jsonb)
     from public.employees e join public.organizations o on o.id = e.org_id
     where e.user_id = app.app_user_id() and e.status = '재직'),
    (select jsonb_build_object(
       'account_type',         'official',
       'employee_id',          null,
       'employee_no',          f.official_no,
       'name',                 f.name,
       'org_name',             o.name,
       'org_path',             o.path,
       'job_type',             null,
       'hire_date',            null,
       'must_change_password', f.must_change_password,
       'privacy_notice_ack',   f.privacy_notice_ack_at is not null,
       'grants', coalesce((
         select jsonb_agg(jsonb_build_object(
                  'area', g.area, 'scope_path', g.scope_path,
                  'scope_mode', g.scope_mode, 'expires_at', g.expires_at)
                order by g.area)
         from public.role_grants g
         where g.user_id = f.user_id and (g.expires_at is null or g.expires_at > now())
       ), '[]'::jsonb))
     from public.officials f join public.organizations o on o.id = f.org_id
     where f.user_id = app.app_user_id() and f.status = '재직'))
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
  update public.officials set privacy_notice_ack_at = now()
  where user_id = app.app_user_id() and status = '재직';
  perform public.write_audit_log('개인정보 처리 안내 확인', 'account',
                                 coalesce(app.my_employee_id(), app.my_official_id())::text);
end $$;

-- 첫 로그인 비밀번호 변경 완료 표시.
-- 비밀번호 자체는 앱이 Supabase Auth(updateUser)로 바꾼 뒤 이 함수를 부른다.
create or replace function public.complete_password_change()
returns void
language plpgsql security definer set search_path = public as $$
begin
  update public.employees set must_change_password = false
  where user_id = app.app_user_id() and status = '재직';
  update public.officials set must_change_password = false
  where user_id = app.app_user_id() and status = '재직';
  perform public.write_audit_log('비밀번호 변경', 'account',
                                 coalesce(app.my_employee_id(), app.my_official_id())::text);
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


-- -----------------------------------------------------------------------------
-- 7. 공고 작성 (설계서 5.3) — 공고와 대상 기관을 한 트랜잭션으로 저장
--    security invoker: 호출자 권한으로 실행되어 notices·notice_targets 의 RLS 가 그대로 적용된다
--    (전체 공고는 시스템 관리자만, 기관 공고는 '소통' 범위 안 기관만, 산안위 공고는 산안위 설치 기관만)
--    대상 기관 하나라도 거부되면 공고도 저장되지 않는다.
-- -----------------------------------------------------------------------------
create or replace function public.create_notice(
  p_type         text,
  p_title        text,
  p_body         text,
  p_link_url     text,
  p_start_at     timestamptz,
  p_end_at       timestamptz,
  p_display_name text,
  p_org_ids      bigint[]
)
returns bigint
language plpgsql security invoker set search_path = public as $$
declare
  v_id     bigint;
  v_global boolean := (p_type = '전체');
begin
  if not v_global and coalesce(array_length(p_org_ids, 1), 0) = 0 then
    raise exception '대상 기관을 하나 이상 선택하세요';
  end if;
  insert into public.notices (type, title, body, link_url, is_global, start_at, end_at, display_name)
  values (p_type, p_title, coalesce(p_body, ''), nullif(p_link_url, ''), v_global,
          coalesce(p_start_at, now()), p_end_at, p_display_name)
  returning id into v_id;
  if not v_global then
    insert into public.notice_targets (notice_id, org_id)
    select v_id, unnest(p_org_ids);
  end if;
  return v_id;
end $$;

revoke all on function public.create_notice(text, text, text, text, timestamptz, timestamptz, text, bigint[]) from public, anon;
grant execute on function public.create_notice(text, text, text, text, timestamptz, timestamptz, text, bigint[]) to authenticated;

-- -----------------------------------------------------------------------------
-- 8. 통계 (설계서 5.2.4: 개인별 상세와 통계 집계 권한 분리)
--    이름·사번 없이 기관·유형·상태별 집계만 돌려준다.
--    시스템 관리자: 전체 기관 / '인사복무' 관리자: 관할 기관 / 그 밖: 빈 목록
--    (시스템 관리자는 신청 행 자체는 볼 수 없고, 이 집계만 본다)
-- -----------------------------------------------------------------------------
create or replace function app.stats_org_visible(p_path text)
returns boolean language sql stable as $$
  select app.is_system_admin() or app.has_scope('인사복무', p_path)
$$;

create or replace function public.request_stats(p_year integer)
returns jsonb
language sql stable security definer set search_path = public as $$
  select coalesce(jsonb_agg(to_jsonb(x) order by x.org_path, x.sort_order, x.status), '[]'::jsonb)
  from (
    select o.path as org_path, o.name as org_name, t.category, r.request_type, t.unit, t.sort_order,
           r.status, count(*) as cnt, count(distinct r.employee_id) as people,
           sum(r.days) as days, sum(coalesce(r.hours, 0)) as hours,
           count(*) filter (where r.timing = '사후') as late_cnt
    from public.leave_requests r
    join public.employees e on e.id = r.employee_id
    join public.organizations o on o.id = e.org_id
    join public.request_types t on t.code = r.request_type
    where extract(year from r.start_date)::int = p_year
      and app.stats_org_visible(o.path)
    group by o.path, o.name, t.category, r.request_type, t.unit, t.sort_order, r.status
  ) x
$$;

create or replace function public.leave_usage_stats(p_year integer)
returns jsonb
language sql stable security definer set search_path = public as $$
  select coalesce(jsonb_agg(to_jsonb(x) order by x.org_path), '[]'::jsonb)
  from (
    select o.path as org_path, o.name as org_name,
           count(distinct t.employee_id) as people,
           coalesce(sum(t.days) filter (where t.transaction_type in ('발생', '이월')), 0) as granted,
           -coalesce(sum(t.days) filter (where t.transaction_type = '사용'), 0)
             - coalesce(sum(t.days) filter (where t.transaction_type = '취소'), 0) as used,
           coalesce(sum(t.days), 0) as remaining
    from public.leave_transactions t
    join public.employees e on e.id = t.employee_id
    join public.organizations o on o.id = e.org_id
    where t.leave_year = p_year and app.stats_org_visible(o.path)
    group by o.path, o.name
  ) x
$$;

revoke all on function public.request_stats(integer) from public, anon;
grant execute on function public.request_stats(integer) to authenticated;
revoke all on function public.leave_usage_stats(integer) from public, anon;
grant execute on function public.leave_usage_stats(integer) to authenticated;
