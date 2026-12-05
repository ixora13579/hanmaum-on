-- =============================================================================
-- 한마음ON  06_grades.sql  —  직무급·단계·적용일과 변경 이력 (설계서 5.5, 6.1, 6.3)
-- 실행 순서: 01_tables → 02_rls → 03_functions → 04_seed → 05_seed_demo_workers → 06_grades
--            (이미 01~05 를 적용한 DB 에서는 이 파일만 실행하면 된다)
-- 기존 데이터를 지우지 않는다: create … if not exists, alter … add column if not exists 만 쓰고,
-- 시연 직원 값 채우기는 직무급이 비어 있는 행에만 한다. 여러 번 실행해도 결과가 같다.
--
-- 원칙
--  * 단계는 자동으로 올리지 않는다. 변경은 관리자가 [직무급·단계 변경](change_employee_grade)으로 확정한다.
--  * 직무급·단계·적용일은 그 함수로만 바뀌고, 바뀔 때마다 이력이 1건 추가된다 (직접 UPDATE 는 트리거가 거부).
--  * 이력은 추가만 된다. 수정·삭제는 정책이 없고 트리거가 한 번 더 막는다.
--  * 평가 점수·평가 내용은 저장하지 않는다. 사유는 정해진 코드로만 남긴다.
--  * 기존 직원의 과거 이력은 만들지 않는다. 이력은 시스템 도입 이후 변경분부터 쌓인다.
--  * 로그기록에는 바뀐 항목 이름만 남기고 값은 남기지 않는다.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. 직무급 기준표 (job_grades)
-- -----------------------------------------------------------------------------
create table if not exists public.job_grades (
    code            text        primary key check (code ~ '^[A-Z0-9_]{1,20}$'),
    name            text        not null unique check (char_length(name) between 1 and 20),   -- 사원·대리·팀장·부장
    sort_order      smallint    not null unique check (sort_order > 0),                       -- 낮을수록 아래 직무급
    max_step        smallint    not null check (max_step between 1 and 99),                   -- 직무급별 최대 단계
    effective_from  date        not null default date '2026-01-01',
    is_active       boolean     not null default true,
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now()
);

-- 가상 기준 (단협·규정이 바뀌면 이 표의 값만 고친다. 이미 있는 행은 건드리지 않는다)
insert into public.job_grades (code, name, sort_order, max_step) values
  ('G1', '사원', 1, 10),
  ('G2', '대리', 2, 10),
  ('G3', '팀장', 3, 10),
  ('G4', '부장', 4, 10)
on conflict (code) do nothing;

drop trigger if exists trg_set_updated_at on public.job_grades;
create trigger trg_set_updated_at before update on public.job_grades
  for each row execute function app.set_updated_at();


-- -----------------------------------------------------------------------------
-- 2. employees 에 직무급·단계·적용일 추가 (적용일 두 개는 빈칸 허용)
-- -----------------------------------------------------------------------------
alter table public.employees add column if not exists grade       text references public.job_grades (name) on update cascade;
alter table public.employees add column if not exists grade_since date;       -- 현 직무급 적용일 (최근 승진일)
alter table public.employees add column if not exists step        smallint;   -- 단계
alter table public.employees add column if not exists step_since  date;       -- 현 단계 적용일 (최근 승급일)

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'employees_grade_step_chk') then
    -- 직무급과 단계는 함께 있거나 함께 비어 있다
    alter table public.employees add constraint employees_grade_step_chk
      check ((grade is null) = (step is null) and (step is null or step between 1 and 99));
  end if;
  if not exists (select 1 from pg_constraint where conname = 'employees_grade_since_chk') then
    alter table public.employees add constraint employees_grade_since_chk
      check (grade_since is null or (grade is not null and grade_since >= hire_date));
  end if;
  if not exists (select 1 from pg_constraint where conname = 'employees_step_since_chk') then
    alter table public.employees add constraint employees_step_since_chk
      check (step_since is null or (step is not null and step_since >= hire_date));
  end if;
end $$;

create index if not exists employees_grade_idx on public.employees (grade);

-- 단계는 직무급별 최대 단계 이하 (기준표를 보므로 CHECK 대신 트리거)
create or replace function app.check_employee_step()
returns trigger language plpgsql security definer set search_path = public as $$
declare v_max smallint;
begin
  if new.grade is null then
    return new;
  end if;
  select max_step into v_max from public.job_grades where name = new.grade;
  if new.step > v_max then
    raise exception '% 직무급의 단계는 1~%입니다', new.grade, v_max;
  end if;
  return new;
end $$;

drop trigger if exists trg_check_employee_step on public.employees;
create trigger trg_check_employee_step before insert or update of grade, step on public.employees
  for each row execute function app.check_employee_step();

-- 직무급·단계·적용일은 [직무급·단계 변경] 함수로만 바꾼다 (이력 없이 바뀌는 것을 막는다).
-- 함수가 같은 트랜잭션 안에서만 켜는 설정값 app.grade_change 를 확인한다.
-- 로그인 사용자(API)만 막고, SQL Editor·시드(소유자)는 막지 않는다. 신규 등록(insert)은 막지 않는다.
create or replace function app.guard_employee_grade()
returns trigger language plpgsql as $$
begin
  if not app.is_end_user() then
    return new;
  end if;
  if (new.grade is distinct from old.grade or new.step is distinct from old.step
      or new.grade_since is distinct from old.grade_since or new.step_since is distinct from old.step_since)
     and coalesce(current_setting('app.grade_change', true), '') <> 'on' then
    raise exception '직무급·단계와 적용일은 [직무급·단계 변경]으로만 바꿀 수 있습니다 (이력 기록)';
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_employee_grade on public.employees;
create trigger trg_guard_employee_grade before update on public.employees
  for each row execute function app.guard_employee_grade();


-- -----------------------------------------------------------------------------
-- 3. 직무급·단계 변경 이력 (employee_grade_history) — 추가만
-- -----------------------------------------------------------------------------
create table if not exists public.employee_grade_history (
    id              bigint generated always as identity primary key,
    employee_id     bigint      not null references public.employees (id),
    change_type     text        not null check (change_type in ('최초등록', '정기승급', '승급보류', '승진', '조정')),
    from_grade      text,
    to_grade        text,
    from_step       smallint,
    to_step         smallint,
    effective_date  date        not null,                                   -- 적용일
    reason_code     text        not null check (reason_code in (
                        '시스템 도입 등록', '근속 1년 충족', '평가결과', '징계', '휴직', '기타 보류 사유',
                        '승진 결정', '입력 오류 정정', '규정 변경', '기타')),
    processed_by    uuid        default app.app_user_id() references auth.users (id) on delete set null,   -- 처리자
    processed_at    timestamptz not null default now()                       -- 처리 일시
);
create index if not exists employee_grade_history_emp_idx
  on public.employee_grade_history (employee_id, effective_date desc, id desc);

-- 변경 유형별로 쓸 수 있는 사유 코드 (앱 core/employees.py 의 REASONS 와 같다)
create or replace function app.grade_reason_ok(p_change_type text, p_reason_code text)
returns boolean language sql immutable as $$
  select case p_change_type
    when '최초등록' then p_reason_code in ('시스템 도입 등록')
    when '정기승급' then p_reason_code in ('근속 1년 충족')
    when '승급보류' then p_reason_code in ('평가결과', '징계', '휴직', '기타 보류 사유')
    when '승진'     then p_reason_code in ('승진 결정')
    when '조정'     then p_reason_code in ('입력 오류 정정', '규정 변경', '기타')
    else false
  end
$$;

-- 이력 추가도 변경 함수 안에서만 (직접 insert 로 가짜 이력을 만들지 못하게)
create or replace function app.guard_grade_history_insert()
returns trigger language plpgsql as $$
begin
  if app.is_end_user() and coalesce(current_setting('app.grade_change', true), '') <> 'on' then
    raise exception '직무급·단계 이력은 [직무급·단계 변경]으로만 추가됩니다';
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_insert on public.employee_grade_history;
create trigger trg_guard_insert before insert on public.employee_grade_history
  for each row execute function app.guard_grade_history_insert();

-- 수정·삭제 차단 (정책이 없는 것에 더해, 소유자 권한으로도 막는다)
create or replace function app.block_grade_history_change()
returns trigger language plpgsql as $$
begin
  raise exception '직무급·단계 이력은 수정하거나 삭제할 수 없습니다';
end $$;

drop trigger if exists trg_block_change on public.employee_grade_history;
create trigger trg_block_change before update or delete on public.employee_grade_history
  for each row execute function app.block_grade_history_change();
drop trigger if exists trg_block_truncate on public.employee_grade_history;
create trigger trg_block_truncate before truncate on public.employee_grade_history
  for each statement execute function app.block_grade_history_change();


-- -----------------------------------------------------------------------------
-- 4. RLS (새 테이블 모두 켬)
--    job_grades            : 조회 로그인 사용자 전체, 쓰기 시스템 권한
--    employee_grade_history: 조회 본인 또는 직원관리와 같은 범위(has_scope 인사복무·시스템 관리자)
--                            추가 같은 범위 + 처리자 = 본인. 수정·삭제 정책 없음
-- -----------------------------------------------------------------------------
alter table public.job_grades             enable row level security;
alter table public.employee_grade_history enable row level security;

revoke all on public.job_grades, public.employee_grade_history from anon;
grant select, insert, update, delete on public.job_grades to authenticated;
revoke update, delete on public.employee_grade_history from authenticated;
grant select, insert on public.employee_grade_history to authenticated;

drop policy if exists job_grades_select on public.job_grades;
drop policy if exists job_grades_insert on public.job_grades;
drop policy if exists job_grades_update on public.job_grades;
drop policy if exists job_grades_delete on public.job_grades;
create policy job_grades_select on public.job_grades for select to authenticated using (true);
create policy job_grades_insert on public.job_grades for insert to authenticated with check (app.is_system_admin());
create policy job_grades_update on public.job_grades for update to authenticated
  using (app.is_system_admin()) with check (app.is_system_admin());
create policy job_grades_delete on public.job_grades for delete to authenticated using (app.is_system_admin());

drop policy if exists employee_grade_history_select on public.employee_grade_history;
drop policy if exists employee_grade_history_insert on public.employee_grade_history;
create policy employee_grade_history_select on public.employee_grade_history for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id))
         or app.is_system_admin());
create policy employee_grade_history_insert on public.employee_grade_history for insert to authenticated
  with check (processed_by = app.app_user_id()
              and (app.has_scope('인사복무', app.employee_org_path(employee_id)) or app.is_system_admin()));

-- 기준표 변경은 로그기록에 남긴다 (이력 테이블은 변경 함수가 직접 남긴다)
drop trigger if exists trg_audit on public.job_grades;
create trigger trg_audit after insert or update or delete on public.job_grades
  for each row execute function app.audit_row_change();


-- -----------------------------------------------------------------------------
-- 5. 직무급·단계 변경 함수 (관리자 화면이 부르는 유일한 변경 경로)
--    security invoker: 직원 행 수정·이력 추가 모두 호출자의 RLS 로 판단한다 (범위 밖이면 못 찾음).
--    한 함수 안에서 직원 행 수정과 이력 추가가 함께 성공하거나 함께 취소된다.
--
--    최초등록: 적용일이 비어 있을 때 처음 채움. 단계 적용일 = p_effective_date, 직무급 적용일 = p_grade_since
--    정기승급: 같은 직무급에서 단계를 올림. 단계 적용일 = 적용일
--    승급보류: 직무급·단계·적용일을 그대로 두고 이력만 남김
--    승진    : 더 높은 직무급으로. 직무급·단계 적용일 = 적용일
--    조정    : 정정. 직무급이 바뀌면 두 적용일, 단계만 바뀌면 단계 적용일 = 적용일
-- -----------------------------------------------------------------------------
create or replace function public.change_employee_grade(
  p_employee_id    bigint,
  p_change_type    text,
  p_to_grade       text,
  p_to_step        integer,
  p_effective_date date,
  p_reason_code    text,
  p_grade_since    date default null
)
returns bigint
language plpgsql security invoker set search_path = public as $$
declare
  e          record;
  v_from_ord smallint;
  v_to_ord   smallint;
  v_max      smallint;
  v_grade    text;
  v_step     integer;
  v_gsince   date;
  v_ssince   date;
  v_changed  text[] := '{}';
  v_id       bigint;
begin
  if app.app_user_id() is null then
    raise exception '로그인한 사용자만 처리할 수 있습니다';
  end if;

  -- 범위 밖 직원·근로자 계정은 RLS 때문에 찾지 못한다 (FOR UPDATE 는 수정 정책도 확인)
  select id, grade, step, grade_since, step_since, hire_date, status
    into e from public.employees where id = p_employee_id for update;
  if not found then
    raise exception '처리할 수 없는 직원입니다 (관리 범위 밖이거나 권한 없음)';
  end if;
  if e.status <> '재직' then
    raise exception '재직 중인 직원만 바꿀 수 있습니다';
  end if;
  if p_change_type is null or p_change_type not in ('최초등록', '정기승급', '승급보류', '승진', '조정') then
    raise exception '변경 유형을 선택하세요';
  end if;
  if not app.grade_reason_ok(p_change_type, p_reason_code) then
    raise exception '% 에 맞는 사유를 선택하세요', p_change_type;
  end if;
  if p_effective_date is null then
    raise exception '적용일을 입력하세요';
  end if;
  if p_effective_date < e.hire_date then
    raise exception '적용일은 입사일(%) 이후여야 합니다', e.hire_date;
  end if;
  if p_effective_date > app.today_kst() + 366 then
    raise exception '적용일은 오늘부터 1년 안이어야 합니다';
  end if;

  if p_change_type = '최초등록' then
    if e.grade_since is not null and e.step_since is not null then
      raise exception '적용일이 이미 입력된 직원입니다. 다른 변경 유형을 고르세요';
    end if;
    if p_grade_since is null then
      raise exception '현 직무급 적용일을 입력하세요';
    end if;
    if p_grade_since < e.hire_date or p_grade_since > p_effective_date then
      raise exception '현 직무급 적용일은 입사일 이후, 현 단계 적용일 이전이어야 합니다';
    end if;
  else
    if e.grade is null or e.grade_since is null or e.step_since is null then
      raise exception '직무급·단계와 적용일이 모두 입력돼야 합니다. 먼저 [최초등록]으로 채우세요';
    end if;
  end if;

  if p_change_type = '승급보류' then
    v_grade := e.grade;  v_step := e.step;  v_gsince := e.grade_since;  v_ssince := e.step_since;
    if p_effective_date < e.step_since then
      raise exception '승급보류 적용일은 현 단계 적용일(%) 이후여야 합니다', e.step_since;
    end if;
  else
    v_grade := p_to_grade;  v_step := p_to_step;
    select max_step, sort_order into v_max, v_to_ord from public.job_grades where name = v_grade and is_active;
    if v_max is null then
      raise exception '직무급을 기준표에서 선택하세요';
    end if;
    if v_step is null or v_step < 1 or v_step > v_max then
      raise exception '% 직무급의 단계는 1~%입니다', v_grade, v_max;
    end if;
    select sort_order into v_from_ord from public.job_grades where name = e.grade;

    if p_change_type = '최초등록' then
      v_gsince := p_grade_since;  v_ssince := p_effective_date;
    elsif p_change_type = '정기승급' then
      if v_grade is distinct from e.grade then
        raise exception '정기승급은 직무급을 바꾸지 않습니다. 직무급을 바꾸려면 [승진] 또는 [조정]을 고르세요';
      end if;
      if v_step <= e.step then
        raise exception '정기승급은 현재 단계(%)보다 높은 단계로만 바꿀 수 있습니다', e.step;
      end if;
      if p_effective_date <= e.step_since then
        raise exception '적용일은 현 단계 적용일(%) 이후여야 합니다', e.step_since;
      end if;
      v_gsince := e.grade_since;  v_ssince := p_effective_date;
    elsif p_change_type = '승진' then
      if v_to_ord <= v_from_ord then
        raise exception '승진은 현재(%)보다 높은 직무급으로만 할 수 있습니다', e.grade;
      end if;
      if p_effective_date <= e.grade_since then
        raise exception '적용일은 현 직무급 적용일(%) 이후여야 합니다', e.grade_since;
      end if;
      v_gsince := p_effective_date;  v_ssince := p_effective_date;
    else  -- 조정
      if v_grade is not distinct from e.grade and v_step is not distinct from e.step then
        raise exception '조정할 직무급이나 단계가 현재와 같습니다';
      end if;
      if v_grade is distinct from e.grade then
        v_gsince := p_effective_date;  v_ssince := p_effective_date;
      else
        v_gsince := e.grade_since;  v_ssince := p_effective_date;
      end if;
    end if;
  end if;

  if v_grade  is distinct from e.grade       then v_changed := v_changed || 'grade'::text;       end if;
  if v_gsince is distinct from e.grade_since then v_changed := v_changed || 'grade_since'::text; end if;
  if v_step   is distinct from e.step        then v_changed := v_changed || 'step'::text;        end if;
  if v_ssince is distinct from e.step_since  then v_changed := v_changed || 'step_since'::text;  end if;

  perform set_config('app.grade_change', 'on', true);
  if array_length(v_changed, 1) > 0 then
    update public.employees
       set grade = v_grade, step = v_step, grade_since = v_gsince, step_since = v_ssince
     where id = p_employee_id;
  end if;
  insert into public.employee_grade_history
    (employee_id, change_type, from_grade, to_grade, from_step, to_step, effective_date, reason_code, processed_by)
  values
    (p_employee_id, p_change_type, e.grade, v_grade, e.step, v_step, p_effective_date, p_reason_code, app.app_user_id())
  returning id into v_id;
  perform set_config('app.grade_change', 'off', true);

  -- 로그기록: 바뀐 항목 이름과 이력 번호만 (값은 남기지 않는다)
  perform public.write_audit_log('직무급·단계 변경', 'employees', p_employee_id::text,
                                 jsonb_build_object('changed', to_jsonb(v_changed), 'history_id', v_id));
  return v_id;
end $$;

revoke all on function public.change_employee_grade(bigint, text, text, integer, date, text, date) from public, anon;
grant execute on function public.change_employee_grade(bigint, text, text, integer, date, text, date) to authenticated;


-- -----------------------------------------------------------------------------
-- 6. 시연 직원 값 채우기 (직무급이 비어 있는 행만. 이미 채운 값·관리자가 바꾼 값은 건드리지 않음)
--    직무급: 기준일(2026-12-01, 퇴직자는 퇴직일)까지 근속 0년 사원, 5년 대리, 12년 팀장, 20년 부장 (가상)
--    단계  : 그 직무급이 된 뒤 1년마다 1단계 (최대 10)
--    적용일: 두 경우를 모두 볼 수 있게 사번 순서로 4가지를 돌아가며 둔다
--      ① 두 적용일 모두 빈칸            → 화면에 "적용일 미입력"
--      ② 둘 다 입력, 단계 적용일 = 최근 입사 기념일 (1년 안 됨)
--      ③ 둘 다 입력, 단계 적용일 = 그보다 1년 전   → 화면에 "승급 검토 대상"
--      ④ 직무급 적용일만 입력, 단계 적용일 빈칸     → "적용일 미입력"
--    과거 이력은 만들지 않는다 (이력은 시스템 도입 이후 변경분부터).
-- -----------------------------------------------------------------------------
with base as (
  select e.id, e.hire_date,
         extract(year from age(coalesce(e.retire_date, date '2026-12-01'), e.hire_date))::int as yrs,
         row_number() over (order by e.employee_no collate "C") as rn
  from public.employees e
  where e.grade is null
),
graded as (
  select b.*,
         case when yrs >= 20 then '부장' when yrs >= 12 then '팀장' when yrs >= 5 then '대리' else '사원' end as g,
         case when yrs >= 20 then 20     when yrs >= 12 then 12     when yrs >= 5 then 5      else 0      end as from_yrs
  from base b
),
dated as (
  select g.*,
         least(10, yrs - from_yrs + 1) as s,
         (hire_date + make_interval(years => from_yrs))::date as g_since,
         (hire_date + make_interval(years => yrs))::date      as last_anniv
  from graded g
)
update public.employees e
   set grade       = d.g,
       step        = d.s,
       grade_since = case when d.rn % 4 = 1 then null else d.g_since end,
       step_since  = case d.rn % 4
                       when 2 then d.last_anniv
                       when 3 then greatest(d.g_since, (d.last_anniv - interval '1 year')::date)
                       else null
                     end
  from dated d
 where e.id = d.id;
