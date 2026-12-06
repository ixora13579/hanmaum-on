-- =============================================================================
-- 한마음ON  07_step_rules.sql  —  승급 주기(3년)·보류 후 재검토(1년)·평가 등급 (설계서 5.5, 6.1, 6.3)
-- 실행 순서: 01 → 02 → 03 → 04 → 05 → 06_grades → 07_step_rules
--            (이미 01~06 을 적용한 DB 에서는 이 파일만 실행하면 된다)
-- 여러 번 실행해도 결과가 같다. DROP TABLE·DELETE·TRUNCATE 는 쓰지 않는다.
--
-- 규칙
--  * 한 단계 승급하려면 현 단계 적용일로부터 만 step_interval_years(기본 3)년이 지나야 한다.
--  * 그래도 평가 결과에 따라 승급이 보류될 수 있다. 보류 후에는 보류 적용일부터
--    hold_review_years(기본 1)년 뒤에 다시 승급 검토 대상이 된다.
--  * 다음 승급 가능일 = max(현 단계 적용일 + step_interval_years,
--                           마지막 승급보류 적용일 + hold_review_years)
--    마지막 보류는 현 단계 적용일 이후(같은 날 포함)의 보류만 센다.
--  * 두 주기는 단체협약으로 바뀔 수 있으므로 job_grades 기준표에 둔다 (코드에 고정하지 않음).
--  * 평가 등급은 S·A·B·C·D 만 저장한다. 점수·평가 내용·코멘트는 저장하지 않는다.
--  * 규정 변경 전 이력은 지우지 않는다. 옛 정기승급 사유 '근속 1년 충족'은 "구 규정 사유"로 제약에 남겨
--    기존 이력을 보존하고, 새로 저장할 때는 쓸 수 없게 한다(app.grade_reason_ok 는 '근속 3년 충족'만).
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. job_grades 에 승급 주기·보류 후 재검토 주기 추가
-- -----------------------------------------------------------------------------
alter table public.job_grades add column if not exists step_interval_years smallint not null default 3
  check (step_interval_years between 1 and 10);      -- 한 단계 승급에 필요한 근속(현 단계 적용일부터)
alter table public.job_grades add column if not exists hold_review_years smallint not null default 1
  check (hold_review_years between 1 and 5);         -- 승급보류 후 다시 검토 대상이 되기까지


-- -----------------------------------------------------------------------------
-- 2. 정기승급 사유 코드: 새 코드 '근속 3년 충족' 추가, 옛 코드 '근속 1년 충족'은 구 규정 사유로 보존
--    · 이력 테이블 CHECK 제약: 두 코드를 모두 허용 (규정 변경 전 이력 보존)
--    · app.grade_reason_ok   : '근속 3년 충족'만 허용 (새로 저장할 때 옛 코드 사용 불가)
--    제약을 바꿀 때는 기존 행이 모두 새 제약을 만족하는지 먼저 확인하고, 아니면 제약을 바꾸지 않고 멈춘다.
-- -----------------------------------------------------------------------------
do $$
declare
  v_name  text;
  v_def   text;
  v_codes text[] := array['시스템 도입 등록', '근속 3년 충족', '근속 1년 충족', '평가결과', '징계', '휴직',
                          '기타 보류 사유', '승진 결정', '입력 오류 정정', '규정 변경', '기타'];
  v_bad   bigint;
begin
  select c.conname, pg_get_constraintdef(c.oid) into v_name, v_def
  from pg_constraint c
  where c.conrelid = 'public.employee_grade_history'::regclass and c.contype = 'c'
    and pg_get_constraintdef(c.oid) like '%reason_code%';
  if v_def is not null and v_def like '%근속 3년 충족%' and v_def like '%근속 1년 충족%' then
    return;                                   -- 이미 바뀜 (다시 실행)
  end if;
  select count(*) into v_bad from public.employee_grade_history where reason_code <> all (v_codes);
  if v_bad > 0 then
    raise exception '새 사유 코드 제약에 맞지 않는 이력이 %건 있어 제약을 바꾸지 않고 멈춥니다', v_bad;
  end if;
  if v_name is not null then
    execute format('alter table public.employee_grade_history drop constraint %I', v_name);
  end if;
  alter table public.employee_grade_history add constraint employee_grade_history_reason_code_check
    check (reason_code in ('시스템 도입 등록', '근속 3년 충족', '근속 1년 충족',   -- 근속 1년 충족 = 구 규정 사유
                           '평가결과', '징계', '휴직', '기타 보류 사유',
                           '승진 결정', '입력 오류 정정', '규정 변경', '기타'));
end $$;

-- 새로 저장할 때 쓸 수 있는 사유 (구 규정 사유 '근속 1년 충족'은 없음)
create or replace function app.grade_reason_ok(p_change_type text, p_reason_code text)
returns boolean language sql immutable as $$
  select case p_change_type
    when '최초등록' then p_reason_code in ('시스템 도입 등록')
    when '정기승급' then p_reason_code in ('근속 3년 충족')
    when '승급보류' then p_reason_code in ('평가결과', '징계', '휴직', '기타 보류 사유')
    when '승진'     then p_reason_code in ('승진 결정')
    when '조정'     then p_reason_code in ('입력 오류 정정', '규정 변경', '기타')
    else false
  end
$$;


-- -----------------------------------------------------------------------------
-- 3. 다음 승급 가능일 (현 단계 적용일이 비어 있으면 null)
--    security invoker: 호출자가 볼 수 있는 직원·이력으로만 계산한다
-- -----------------------------------------------------------------------------
create or replace function app.next_step_date(p_employee_id bigint)
returns date language sql stable as $$
  select greatest(
           (e.step_since + make_interval(years => g.step_interval_years))::date,
           (select (max(h.effective_date) + make_interval(years => g.hold_review_years))::date
              from public.employee_grade_history h
             where h.employee_id = e.id and h.change_type = '승급보류' and h.effective_date >= e.step_since))
  from public.employees e join public.job_grades g on g.name = e.grade
  where e.id = p_employee_id and e.step_since is not null
$$;


-- -----------------------------------------------------------------------------
-- 4. 직무급·단계 변경 함수 (06 의 함수를 바꿈: 정기승급은 한 단계씩, 다음 승급 가능일 이후만)
--    다음 승급 가능일 전에 바꿔야 하는 예외는 '조정'으로 처리한다.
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
  v_next     date;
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
      if v_step <> e.step + 1 then
        raise exception '정기승급은 한 단계(% → %)씩만 올릴 수 있습니다. 그 밖의 변경은 [조정]으로 처리하세요',
                        e.step, e.step + 1;
      end if;
      v_next := app.next_step_date(e.id);
      if p_effective_date < v_next then
        raise exception '다음 승급 가능일(%) 이후에 정기승급할 수 있습니다', to_char(v_next, 'YYYY-MM-DD');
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
-- 5. 평가 등급 (employee_evaluations) — 민감 인사정보
--    (직원, 평가 연도)당 하나. 등급은 S·A·B·C·D 만. 점수·평가 내용·코멘트 열은 두지 않는다.
-- -----------------------------------------------------------------------------
create table if not exists public.employee_evaluations (
    id           bigint generated always as identity primary key,
    employee_id  bigint      not null references public.employees (id),
    eval_year    smallint    not null check (eval_year between 2000 and 2100),
    rating       text        not null check (rating in ('S', 'A', 'B', 'C', 'D')),
    entered_by   uuid        default app.app_user_id() references auth.users (id) on delete set null,   -- 입력자
    entered_at   timestamptz not null default now(),                                                    -- 입력 일시
    constraint employee_evaluations_unique unique (employee_id, eval_year)
);

-- 수정은 등급만. 입력자·입력 일시는 마지막으로 입력·수정한 사람과 시각으로 바꾼다
create or replace function app.guard_evaluation_change()
returns trigger language plpgsql as $$
begin
  if new.employee_id is distinct from old.employee_id or new.eval_year is distinct from old.eval_year then
    raise exception '평가 등급은 등급만 수정할 수 있습니다 (직원·연도 변경 불가)';
  end if;
  if app.is_end_user() then
    new.entered_by := app.app_user_id();
    new.entered_at := now();
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_change on public.employee_evaluations;
create trigger trg_guard_change before update on public.employee_evaluations
  for each row execute function app.guard_evaluation_change();

-- 로그기록: "평가 등급 입력/수정". 등급 값은 남기지 않는다 (직원 id·연도·바뀐 항목 이름만)
create or replace function app.audit_evaluation()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  if tg_op = 'UPDATE' and new.rating is not distinct from old.rating then
    return null;
  end if;
  insert into public.audit_log (actor_id, action, target_type, target_id, detail)
  values (app.app_user_id(),
          case tg_op when 'INSERT' then '평가 등급 입력' else '평가 등급 수정' end,
          'employee_evaluations', new.id::text,
          jsonb_build_object('employee_id', new.employee_id, 'eval_year', new.eval_year,
                             'changed', jsonb_build_array('rating')));
  return null;
end $$;

drop trigger if exists trg_audit on public.employee_evaluations;
create trigger trg_audit after insert or update on public.employee_evaluations
  for each row execute function app.audit_evaluation();

-- RLS: 조회는 본인 또는 has_scope(인사복무). 시스템 관리자 예외 없음 (개인별 등급 조회 불가).
--      입력·수정은 has_scope(인사복무) 관리자만. 삭제 정책 없음. anon 권한 없음.
alter table public.employee_evaluations enable row level security;

revoke all on public.employee_evaluations from anon;
revoke delete, truncate on public.employee_evaluations from authenticated;
grant select, insert, update on public.employee_evaluations to authenticated;

drop policy if exists employee_evaluations_select on public.employee_evaluations;
drop policy if exists employee_evaluations_insert on public.employee_evaluations;
drop policy if exists employee_evaluations_update on public.employee_evaluations;
create policy employee_evaluations_select on public.employee_evaluations for select to authenticated
  using (employee_id = app.my_employee_id()
         or app.has_scope('인사복무', app.employee_org_path(employee_id)));
create policy employee_evaluations_insert on public.employee_evaluations for insert to authenticated
  with check (entered_by = app.app_user_id()
              and app.has_scope('인사복무', app.employee_org_path(employee_id)));
create policy employee_evaluations_update on public.employee_evaluations for update to authenticated
  using      (app.has_scope('인사복무', app.employee_org_path(employee_id)))
  with check (app.has_scope('인사복무', app.employee_org_path(employee_id)));


-- -----------------------------------------------------------------------------
-- 6. 시연 직원 값 다시 계산 (이력이 한 건도 없는 직원만. 관리자가 바꾼 직원은 건드리지 않음)
--    예: 화면 시험 중 옛 규칙으로 정기승급(4→5단계, 2026-03-01)한 demo-worker5 는 이력이 있으므로 그대로 둔다.
--    직무급은 06 과 같고, 단계는 "승급 주기(기준표, 기본 3년)마다 1단계"로 다시 채운다.
--    적용일 4가지 경우는 06 과 같은 사번 순서로 유지한다.
--      ① 두 적용일 모두 빈칸
--      ② 둘 다 입력, 단계 적용일 = 마지막 승급일 (다음 승급 가능일 전 → 검토 대상 아님)
--      ③ 둘 다 입력, 한 단계 낮고 단계 적용일 = 그 이전 승급일 (다음 승급 가능일 지남 → 검토 대상)
--         (그 직무급에서 아직 1단계인 직원은 이전 승급일이 없어 ②와 같게 둔다)
--      ④ 현 직무급 적용일만 입력, 현 단계 적용일 빈칸
-- -----------------------------------------------------------------------------
with base as (
  select e.id, e.hire_date,
         extract(year from age(coalesce(e.retire_date, date '2026-12-01'), e.hire_date))::int as yrs,
         row_number() over (order by e.employee_no collate "C") as rn,
         not exists (select 1 from public.employee_grade_history h where h.employee_id = e.id) as no_history
  from public.employees e
),
graded as (
  select b.*,
         case when yrs >= 20 then '부장' when yrs >= 12 then '팀장' when yrs >= 5 then '대리' else '사원' end as g,
         case when yrs >= 20 then 20     when yrs >= 12 then 12     when yrs >= 5 then 5      else 0      end as from_yrs
  from base b
),
stepped as (
  select gr.*, jg.step_interval_years as iv,
         least(jg.max_step, (gr.yrs - gr.from_yrs) / jg.step_interval_years + 1) as s,
         (gr.hire_date + make_interval(years => gr.from_yrs))::date as g_since
  from graded gr join public.job_grades jg on jg.name = gr.g
),
dated as (
  select st.*,
         (st.g_since + make_interval(years => (st.s - 1) * st.iv))::date as last_step
  from stepped st
)
update public.employees e
   set grade       = d.g,
       step        = case when d.rn % 4 = 3 and d.s > 1 then d.s - 1 else d.s end,
       grade_since = case when d.rn % 4 = 1 then null else d.g_since end,
       step_since  = case d.rn % 4
                       when 2 then d.last_step
                       when 3 then case when d.s > 1 then (d.last_step - make_interval(years => d.iv))::date
                                        else d.last_step end
                       else null
                     end
  from dated d
 where e.id = d.id and d.no_history
   and (e.grade, e.step, e.grade_since, e.step_since) is distinct from
       (d.g,
        case when d.rn % 4 = 3 and d.s > 1 then d.s - 1 else d.s end,
        case when d.rn % 4 = 1 then null else d.g_since end,
        case d.rn % 4
          when 2 then d.last_step
          when 3 then case when d.s > 1 then (d.last_step - make_interval(years => d.iv))::date else d.last_step end
          else null
        end);


-- -----------------------------------------------------------------------------
-- 7. 시연 직원 2025년 평가 등급 (가상). 이미 있는 (직원, 연도)는 건드리지 않는다.
--    정기승급 시연: demo-worker9 (B-2기관, 대리 1단계, 현 단계 적용일 2023-01-02 → 다음 승급 가능일
--                   2026-01-02 지남, 2025년 B) → demo-org1 (B기관 하위 전체)
--    승급보류 시연: demo-worker5 (B-1기관, 2025년 C). 이력이 없는 DB 에서는 승급 검토 대상이다.
--                   화면 시험으로 이력이 생긴 DB 에서는 검토 대상이 아니어도 승급보류는 저장할 수 있다.
-- -----------------------------------------------------------------------------
insert into public.employee_evaluations (employee_id, eval_year, rating)
select e.id, 2025, v.rating
from (values
  ('demo-worker',  'B'),
  ('demo-worker5', 'C'),
  ('demo-worker6', 'A'),
  ('demo-worker9', 'B'),
  ('demo-worker12', 'S'),
  ('demo-worker16', 'D'),
  ('E2016001',     'B')
) as v(employee_no, rating)
join public.employees e on e.employee_no = v.employee_no
on conflict (employee_id, eval_year) do nothing;
