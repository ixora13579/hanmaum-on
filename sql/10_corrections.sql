-- =============================================================================
-- 한마음ON  10_corrections.sql  —  정정 기능 (직무급·단계 이력 정정 취소, 증명서 파일 무효) + 공고 데이터 정리
-- 실행 순서: 01 → … → 09_certificate_issuing → 10_corrections  (01~09 를 적용했으면 이 파일만)
-- 여러 번 실행해도 결과가 같다. DROP TABLE·DELETE·TRUNCATE 는 쓰지 않는다. 새 테이블은 없다(열만 추가).
--
-- 원칙 (설계서 5.5, 5.2.8, 7.5)
--  * 사람은 실수를 한다. 지우지는 않고, 시스템 관리자가 "정정 취소"·"무효" 표시를 남긴다(누가·언제·사유).
--  * 시스템 관리자는 개인 상세를 보지 않는다: 정정은 사번·발급번호로 찾은 그 1건만 함수로 돌려주고,
--    찾은 것 자체를 로그기록("정정 대상 조회")에 남긴다.
--  * 로그기록에는 행위와 대상 번호만 남긴다(값·사유 없음). 로그기록은 계속 수정·삭제할 수 없다.
--
-- 직무급·단계 이력 정정 취소
--  * 가장 최근 이력부터 차례로만 취소한다(중간 이력을 취소하면 그 뒤 이력과 직원 값이 어긋나기 때문).
--  * 취소하면 직원 값을 그 이력 직전 상태로 되돌린다. 10 이후 이력은 변경 전후 적용일을 저장하므로 정확히
--    되돌리고, 10 이전 이력은 변경 전 적용일이 없어 그 이력이 바꾼 적용일은 비운다("적용일 미입력").
--  * 취소된 이력은 지우지 않고 화면에 줄을 그어 계속 보여 준다. 다음 승급 가능일 계산에서는 뺀다.
--
-- 증명서 파일 무효
--  * 현재 연결된 파일을 무효로 표시한다(파일·행은 지우지 않음). 직원은 무효 파일을 내려받을 수 없고,
--    'PDF 내려받기' 신청은 무효 파일로 발급할 수 없다. 담당자가 다시 올리거나 재발급하면 새 파일이 유효해진다.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. 직무급·단계 이력: 정정 취소 표시와 변경 전후 적용일
-- -----------------------------------------------------------------------------
alter table public.employee_grade_history add column if not exists cancelled_at       timestamptz;
alter table public.employee_grade_history add column if not exists cancelled_by       uuid references auth.users (id) on delete set null;
alter table public.employee_grade_history add column if not exists cancel_reason      text;
alter table public.employee_grade_history add column if not exists before_grade_since date;
alter table public.employee_grade_history add column if not exists before_step_since  date;
alter table public.employee_grade_history add column if not exists after_grade_since  date;
alter table public.employee_grade_history add column if not exists after_step_since   date;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'employee_grade_history_cancel_chk') then
    alter table public.employee_grade_history add constraint employee_grade_history_cancel_chk check (
      (cancelled_at is null and cancelled_by is null and cancel_reason is null)
      or (cancelled_at is not null and char_length(cancel_reason) between 1 and 200));
  end if;
end $$;

-- 수정·삭제 차단을 유지하되, 정정 함수(설정값 app.grade_history_edit)만 '비어 있던' 정정·적용일 열을 채울 수 있다
create or replace function app.block_grade_history_change()
returns trigger language plpgsql as $$
begin
  if tg_op = 'UPDATE' and coalesce(current_setting('app.grade_history_edit', true), '') = 'on'
     and (new.id, new.employee_id, new.change_type, new.from_grade, new.to_grade, new.from_step, new.to_step,
          new.effective_date, new.reason_code, new.processed_by, new.processed_at)
         is not distinct from
         (old.id, old.employee_id, old.change_type, old.from_grade, old.to_grade, old.from_step, old.to_step,
          old.effective_date, old.reason_code, old.processed_by, old.processed_at)
     and (old.cancelled_at is null or (new.cancelled_at, new.cancelled_by, new.cancel_reason)
                                      is not distinct from (old.cancelled_at, old.cancelled_by, old.cancel_reason))
     and (old.before_grade_since is null or new.before_grade_since is not distinct from old.before_grade_since)
     and (old.before_step_since  is null or new.before_step_since  is not distinct from old.before_step_since)
     and (old.after_grade_since  is null or new.after_grade_since  is not distinct from old.after_grade_since)
     and (old.after_step_since   is null or new.after_step_since   is not distinct from old.after_step_since) then
    return new;
  end if;
  raise exception '직무급·단계 이력은 수정하거나 삭제할 수 없습니다 (정정은 시스템 관리자의 [정정 취소]로)';
end $$;

-- 10 이전 이력 보완(비어 있는 칸만): 직원별 가장 최근 이력의 '변경 후' 적용일 = 지금 직원 값,
-- 승급보류는 적용일을 바꾸지 않으므로 변경 전 = 변경 후
do $$
begin
  perform set_config('app.grade_history_edit', 'on', true);
  update public.employee_grade_history h
     set after_grade_since = e.grade_since, after_step_since = e.step_since
    from public.employees e
   where e.id = h.employee_id and h.after_grade_since is null and h.after_step_since is null
     and h.cancelled_at is null
     and h.id = (select h2.id from public.employee_grade_history h2
                 where h2.employee_id = h.employee_id and h2.cancelled_at is null
                 order by h2.processed_at desc, h2.id desc limit 1);
  update public.employee_grade_history
     set before_grade_since = after_grade_since, before_step_since = after_step_since
   where change_type = '승급보류' and before_grade_since is null and before_step_since is null
     and (after_grade_since is not null or after_step_since is not null);
  perform set_config('app.grade_history_edit', 'off', true);
end $$;

-- 다음 승급 가능일: 정정 취소된 승급보류는 세지 않는다 (07 의 함수를 바꿈)
create or replace function app.next_step_date(p_employee_id bigint)
returns date language sql stable as $$
  select greatest(
           (e.step_since + make_interval(years => g.step_interval_years))::date,
           (select (max(h.effective_date) + make_interval(years => g.hold_review_years))::date
              from public.employee_grade_history h
             where h.employee_id = e.id and h.change_type = '승급보류' and h.cancelled_at is null
               and h.effective_date >= e.step_since))
  from public.employees e join public.job_grades g on g.name = e.grade
  where e.id = p_employee_id and e.step_since is not null
$$;


-- -----------------------------------------------------------------------------
-- 2. 직무급·단계 변경 함수: 이력에 변경 전후 적용일도 저장 (07 의 함수를 바꿈, 규칙은 같다)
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
    (employee_id, change_type, from_grade, to_grade, from_step, to_step, effective_date, reason_code, processed_by,
     before_grade_since, before_step_since, after_grade_since, after_step_since)       -- 정정 취소 때 되돌릴 값
  values
    (p_employee_id, p_change_type, e.grade, v_grade, e.step, v_step, p_effective_date, p_reason_code, app.app_user_id(),
     e.grade_since, e.step_since, v_gsince, v_ssince)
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
-- 3. 정정 대상 찾기 (시스템 관리자, 사번으로 찾은 그 직원의 이력만. 이름 없음. 조회를 로그기록에 남김)
-- -----------------------------------------------------------------------------
create or replace function public.correction_lookup_grade(p_employee_no text)
returns table (history_id bigint, employee_no text, change_type text, from_grade text, to_grade text,
               from_step smallint, to_step smallint, effective_date date, reason_code text, processed_at timestamptz,
               cancelled_at timestamptz, cancel_reason text, can_cancel boolean)
language plpgsql security definer set search_path = public as $$
declare v_emp bigint;
begin
  if not app.is_system_admin() then
    raise exception '시스템 관리자만 정정할 수 있습니다';
  end if;
  select e.id into v_emp from public.employees e where e.employee_no = trim(p_employee_no);
  if v_emp is null then
    raise exception '해당 사번의 직원이 없습니다';
  end if;
  perform public.write_audit_log('정정 대상 조회', 'employees', v_emp::text, '{}'::jsonb);
  return query
    select h.id, trim(p_employee_no), h.change_type, h.from_grade, h.to_grade, h.from_step, h.to_step,
           h.effective_date, h.reason_code, h.processed_at, h.cancelled_at, h.cancel_reason,
           h.cancelled_at is null and h.id = (select h2.id from public.employee_grade_history h2
                                               where h2.employee_id = v_emp and h2.cancelled_at is null
                                               order by h2.processed_at desc, h2.id desc limit 1)
    from public.employee_grade_history h
    where h.employee_id = v_emp
    order by h.processed_at desc, h.id desc;
end $$;
revoke all on function public.correction_lookup_grade(text) from public, anon;
grant execute on function public.correction_lookup_grade(text) to authenticated;


-- -----------------------------------------------------------------------------
-- 4. 직무급·단계 이력 정정 취소 (시스템 관리자, 가장 최근 이력부터, 사유 필수)
-- -----------------------------------------------------------------------------
create or replace function public.cancel_grade_history(p_history_id bigint, p_reason text)
returns void
language plpgsql security definer set search_path = public as $$
declare
  h       record;
  e       record;
  v_latest bigint;
  v_gs    date;
  v_ss    date;
begin
  if not app.is_system_admin() then
    raise exception '시스템 관리자만 정정할 수 있습니다';
  end if;
  if p_reason is null or char_length(trim(p_reason)) not between 1 and 200 then
    raise exception '정정 사유를 1~200자로 입력하세요';
  end if;
  select * into h from public.employee_grade_history where id = p_history_id for update;
  if not found then
    raise exception '해당 이력이 없습니다';
  end if;
  if h.cancelled_at is not null then
    raise exception '이미 정정 취소된 이력입니다';
  end if;
  select id into v_latest from public.employee_grade_history
   where employee_id = h.employee_id and cancelled_at is null
   order by processed_at desc, id desc limit 1;
  if v_latest <> h.id then
    raise exception '가장 최근 이력부터 차례로 정정 취소할 수 있습니다 (나중에 처리된 이력이 있습니다)';
  end if;
  select id, grade, step, grade_since, step_since into e from public.employees where id = h.employee_id for update;

  -- 되돌릴 적용일: 저장된 변경 전 값, 없으면(10 이전 이력) 이 이력이 바꾸지 않은 적용일만 유지
  v_gs := coalesce(h.before_grade_since,
                   case when h.change_type in ('최초등록', '승진')
                          or (h.change_type = '조정' and h.from_grade is distinct from h.to_grade) then null
                        else e.grade_since end);
  v_ss := coalesce(h.before_step_since,
                   case when h.change_type = '승급보류' then e.step_since else null end);
  if h.from_grade is null then
    v_gs := null;
  end if;
  if h.from_step is null then
    v_ss := null;
  end if;

  perform set_config('app.grade_history_edit', 'on', true);
  update public.employee_grade_history
     set cancelled_at = now(), cancelled_by = app.app_user_id(), cancel_reason = trim(p_reason)
   where id = h.id;
  perform set_config('app.grade_history_edit', 'off', true);

  update public.employees
     set grade = h.from_grade, step = h.from_step, grade_since = v_gs, step_since = v_ss
   where id = h.employee_id;
  perform public.write_audit_log('직무급·단계 이력 정정 취소', 'employee_grade_history', h.id::text, '{}'::jsonb);
end $$;
revoke all on function public.cancel_grade_history(bigint, text) from public, anon;
grant execute on function public.cancel_grade_history(bigint, text) to authenticated;


-- -----------------------------------------------------------------------------
-- 5. 증명서 파일 무효 표시
-- -----------------------------------------------------------------------------
alter table public.certificate_requests add column if not exists file_voided_at   timestamptz;
alter table public.certificate_requests add column if not exists file_voided_by   uuid references auth.users (id) on delete set null;
alter table public.certificate_requests add column if not exists file_void_reason text;
alter table public.certificate_file_history add column if not exists voided_at   timestamptz;   -- 무효였던 파일이 재발급으로 바뀐 경우
alter table public.certificate_file_history add column if not exists void_reason text;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'certificate_requests_void_chk') then
    alter table public.certificate_requests add constraint certificate_requests_void_chk check (
      (file_voided_at is null and file_voided_by is null and file_void_reason is null)
      or (file_voided_at is not null and file_path is not null and char_length(file_void_reason) between 1 and 200));
  end if;
end $$;

-- 파일 열 보호 + 'PDF 내려받기'는 유효한(무효가 아닌) PDF 가 있어야 발급 (09 의 함수를 바꿈)
create or replace function app.guard_certificate_file()
returns trigger language plpgsql as $$
begin
  if app.is_end_user()
     and (new.file_path, new.file_sha256, new.file_uploaded_at, new.file_uploaded_by,
          new.file_voided_at, new.file_voided_by, new.file_void_reason)
         is distinct from (old.file_path, old.file_sha256, old.file_uploaded_at, old.file_uploaded_by,
                           old.file_voided_at, old.file_voided_by, old.file_void_reason) then
    raise exception '증명서 파일은 [파일 올리기]·[재발급]·[무효 처리]로만 바꿀 수 있습니다';
  end if;
  if old.status = '신청' and new.status = '발급' and new.receive_method = 'PDF 내려받기'
     and (new.file_path is null or new.file_voided_at is not null) then
    raise exception '직인을 찍은 증명서 PDF 를 올려야 발급할 수 있습니다 (무효 처리된 파일은 다시 올리세요)';
  end if;
  return new;
end $$;

-- 내려받기 권한: 신청 직원 본인은 무효가 아닌 파일만, 같은 범위 관리자는 확인용으로 모두 (시스템 관리자 예외 없음)
create or replace function app.cert_file_read_ok_name(p_name text)
returns boolean language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from public.certificate_requests r
    where r.id = app.cert_request_id_of(p_name)
      and (app.has_scope('인사복무', app.employee_org_path(r.employee_id))
           or (r.employee_id = app.my_employee_id()
               and not (r.file_path = p_name and r.file_voided_at is not null)
               and not exists (select 1 from public.certificate_file_history fh
                               where fh.request_id = r.id and fh.file_path = p_name and fh.voided_at is not null))))
$$;

drop policy if exists certificates_select on storage.objects;
create policy certificates_select on storage.objects for select to authenticated
  using (bucket_id = 'certificates' and app.cert_file_read_ok_name(name));

-- 파일 연결 (08 의 함수를 바꿈: 새 파일이면 무효 표시를 지운다)
create or replace function public.attach_certificate_file(p_request_id bigint, p_path text, p_sha256 text)
returns void
language plpgsql security definer set search_path = public as $$
declare
  r record;
begin
  if app.app_user_id() is null then
    raise exception '로그인한 사용자만 처리할 수 있습니다';
  end if;
  select id, employee_id, status into r from public.certificate_requests where id = p_request_id for update;
  if not found or not app.has_scope('인사복무', app.employee_org_path(r.employee_id)) then
    raise exception '처리할 수 없는 신청입니다 (관할 밖이거나 권한 없음)';
  end if;
  if r.status <> '신청' then
    raise exception '발급 전(신청 상태)에만 파일을 올릴 수 있습니다. 발급 뒤에는 [재발급]을 사용하세요';
  end if;
  if app.cert_request_id_of(p_path) is distinct from p_request_id or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception '파일 경로 또는 확인값 형식이 맞지 않습니다';
  end if;
  if not exists (select 1 from storage.objects o
                 where o.bucket_id = 'certificates' and o.name = p_path
                   and coalesce(o.owner_id, o.owner::text) = app.app_user_id()::text) then
    raise exception '올린 파일을 찾을 수 없습니다. 다시 올려 주세요';
  end if;
  update public.certificate_requests
     set file_path = p_path, file_sha256 = p_sha256, file_uploaded_at = now(), file_uploaded_by = app.app_user_id(),
         file_voided_at = null, file_voided_by = null, file_void_reason = null
   where id = p_request_id;
  perform public.write_audit_log('증명서 파일 올리기', 'certificate_requests', p_request_id::text, '{}'::jsonb);
end $$;
revoke all on function public.attach_certificate_file(bigint, text, text) from public, anon;
grant execute on function public.attach_certificate_file(bigint, text, text) to authenticated;

-- 재발급 (08 의 함수를 바꿈: 이전 파일의 무효 표시를 이력에 옮기고 새 파일은 유효)
create or replace function public.reissue_certificate(p_request_id bigint, p_path text, p_sha256 text)
returns text
language plpgsql security definer set search_path = public as $$
declare
  r      record;
  v_n    integer;
  v_base text;
  v_no   text;
begin
  if app.app_user_id() is null then
    raise exception '로그인한 사용자만 처리할 수 있습니다';
  end if;
  select id, employee_id, status, issue_no, issued_at, file_path, file_sha256, file_uploaded_at, file_uploaded_by,
         file_voided_at, file_void_reason
    into r from public.certificate_requests where id = p_request_id for update;
  if not found or not app.has_scope('인사복무', app.employee_org_path(r.employee_id)) then
    raise exception '처리할 수 없는 신청입니다 (관할 밖이거나 권한 없음)';
  end if;
  if r.status <> '발급' then
    raise exception '발급된 증명서만 재발급할 수 있습니다';
  end if;
  if app.cert_request_id_of(p_path) is distinct from p_request_id or p_sha256 !~ '^[0-9a-f]{64}$'
     or p_path = r.file_path then
    raise exception '파일 경로 또는 확인값 형식이 맞지 않습니다';
  end if;
  if not exists (select 1 from storage.objects o
                 where o.bucket_id = 'certificates' and o.name = p_path
                   and coalesce(o.owner_id, o.owner::text) = app.app_user_id()::text) then
    raise exception '올린 파일을 찾을 수 없습니다. 다시 올려 주세요';
  end if;

  v_n := coalesce(substring(r.issue_no from '-R([0-9]+)$')::int, 0) + 1;     -- 재발급 횟수
  if r.file_path is not null then                                            -- 이전 파일은 이력으로
    insert into public.certificate_file_history
      (request_id, issue_no, file_path, file_sha256, file_uploaded_at, file_uploaded_by, issued_at, replaced_by,
       voided_at, void_reason)
    values (r.id, r.issue_no, r.file_path, r.file_sha256, r.file_uploaded_at, r.file_uploaded_by, r.issued_at,
            app.app_user_id(), r.file_voided_at, r.file_void_reason);
  end if;
  v_base := regexp_replace(r.issue_no, '-R[0-9]+$', '');
  v_no := v_base || '-R' || v_n;

  update public.certificate_requests
     set file_path = p_path, file_sha256 = p_sha256, file_uploaded_at = now(), file_uploaded_by = app.app_user_id(),
         file_voided_at = null, file_voided_by = null, file_void_reason = null,
         issue_no = v_no, issued_by = app.app_user_id(), issued_at = now()
   where id = r.id;
  perform public.write_audit_log('증명서 재발급', 'certificate_requests', p_request_id::text, '{}'::jsonb);
  return v_no;
end $$;
revoke all on function public.reissue_certificate(bigint, text, text) from public, anon;
grant execute on function public.reissue_certificate(bigint, text, text) to authenticated;

-- 정정 대상 찾기 (시스템 관리자, 발급번호로 찾은 그 1건. 이름·파일 경로 없음. 조회를 로그기록에 남김)
create or replace function public.correction_lookup_certificate(p_issue_no text)
returns table (request_id bigint, issue_no text, employee_no text, cert_type text, status text, receive_method text,
               issued_at timestamptz, issue_org_name text, has_file boolean, file_uploaded_at timestamptz,
               file_voided_at timestamptz, file_void_reason text)
language plpgsql security definer set search_path = public as $$
declare v_id bigint;
begin
  if not app.is_system_admin() then
    raise exception '시스템 관리자만 정정할 수 있습니다';
  end if;
  select r.id into v_id from public.certificate_requests r where r.issue_no = trim(p_issue_no);
  if v_id is null then
    raise exception '해당 발급번호의 증명서가 없습니다';
  end if;
  perform public.write_audit_log('정정 대상 조회', 'certificate_requests', v_id::text, '{}'::jsonb);
  return query
    select r.id, r.issue_no, e.employee_no, r.cert_type, r.status, r.receive_method, r.issued_at, o.name,
           r.file_path is not null, r.file_uploaded_at, r.file_voided_at, r.file_void_reason
    from public.certificate_requests r
    join public.employees e on e.id = r.employee_id
    left join public.organizations o on o.id = r.issue_org_id
    where r.id = v_id;
end $$;
revoke all on function public.correction_lookup_certificate(text) from public, anon;
grant execute on function public.correction_lookup_certificate(text) to authenticated;

-- 증명서 파일 무효 처리 (시스템 관리자, 사유 필수, 파일은 지우지 않음)
create or replace function public.void_certificate_file(p_request_id bigint, p_reason text)
returns void
language plpgsql security definer set search_path = public as $$
declare r record;
begin
  if not app.is_system_admin() then
    raise exception '시스템 관리자만 정정할 수 있습니다';
  end if;
  if p_reason is null or char_length(trim(p_reason)) not between 1 and 200 then
    raise exception '무효 사유를 1~200자로 입력하세요';
  end if;
  select id, file_path, file_voided_at into r from public.certificate_requests where id = p_request_id for update;
  if not found or r.file_path is null then
    raise exception '무효 처리할 파일이 없습니다';
  end if;
  if r.file_voided_at is not null then
    raise exception '이미 무효 처리된 파일입니다';
  end if;
  update public.certificate_requests
     set file_voided_at = now(), file_voided_by = app.app_user_id(), file_void_reason = trim(p_reason)
   where id = r.id;
  perform public.write_audit_log('증명서 파일 무효', 'certificate_requests', r.id::text, '{}'::jsonb);
end $$;
revoke all on function public.void_certificate_file(bigint, text) from public, anon;
grant execute on function public.void_certificate_file(bigint, text) to authenticated;


-- -----------------------------------------------------------------------------
-- 6. 공고 데이터 정리 (설계서 5.3: 실제 뉴스·인물·기관을 공고로 쓰지 않는다)
--    실제 뉴스 제목으로 올라간 공고를 가상 공고로 바꾸고(링크 없음), 산안위 가상 공고 1건을 더한다.
-- -----------------------------------------------------------------------------
update public.notices
   set title = '[안전] 겨울철 한파 대비 옥외작업 안전수칙 안내',
       body = '한파특보가 내리면 옥외작업을 줄이고, 방한복·보온 장구를 갖추고, 따뜻한 쉼터에서 자주 쉬세요. (가상 공고)',
       link_url = null
 where title like '세종 전의면 야산서 산불%';

insert into public.notices (type, title, body, link_url, is_global, pinned, start_at, end_at, author_id, display_name)
select '산안위', '[산안위] 2026년 4분기 산업안전보건위원회 개최 결과(가상)',
       '2026년 4분기 산업안전보건위원회를 열어 동절기 안전대책과 안전교육 계획을 심의했습니다. (가상 공고)',
       null, false, false, timestamptz '2026-12-05 09:00+09', null,
       (select user_id from public.officials where official_no = 'demo-org1'), 'B기관'
where not exists (select 1 from public.notices where title = '[산안위] 2026년 4분기 산업안전보건위원회 개최 결과(가상)');

insert into public.notice_targets (notice_id, org_id)
select n.id, o.id from public.notices n join public.organizations o on o.path = 'HQ.B'
where n.title = '[산안위] 2026년 4분기 산업안전보건위원회 개최 결과(가상)'
  and not exists (select 1 from public.notice_targets t where t.notice_id = n.id and t.org_id = o.id);
