-- =============================================================================
-- 한마음ON  sql/tests/test_grades.sql  —  직무급·단계·이력 RLS·변경 함수 검증 (06_grades·07_step_rules 적용 후)
--
-- * 01~07 을 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 직원 값·이력·로그기록에 아무것도 남지 않는다.
-- * 실패하면 'FAIL: …' 예외로 멈춘다. 끝까지 가면 마지막에 expect 열 하나짜리 결과가 나온다.
-- * 시연 계정이 연결돼 있어야 한다: demo-org2(HQ.B.B1 인사복무), demo-admin(시스템), demo-worker5·6·8.
-- =============================================================================

begin;

create function pg_temp.expect(ok boolean, msg text) returns void language plpgsql as $$
begin
  if ok is distinct from true then
    raise exception 'FAIL: %', msg;
  end if;
  raise notice 'PASS: %', msg;
end $$;

create function pg_temp.expect_blocked(stmt text, msg text) returns void language plpgsql as $$
declare n bigint;
begin
  begin
    execute stmt;
    get diagnostics n = row_count;
  exception when others then
    raise notice 'PASS: % (거부: %)', msg, left(sqlerrm, 60);
    return;
  end;
  if n = 0 then
    raise notice 'PASS: % (0행)', msg;
  else
    raise exception 'FAIL: % (% 행이 처리됨)', msg, n;
  end if;
end $$;

create function pg_temp.act_as(p_no text) returns void language plpgsql as $$
declare uid uuid;
begin
  execute 'reset role';
  select coalesce((select user_id from public.employees where employee_no = p_no),
                  (select user_id from public.officials where official_no = p_no)) into uid;
  if uid is null then
    raise exception 'FAIL: % 의 로그인 계정이 연결되지 않았습니다', p_no;
  end if;
  perform set_config('request.jwt.claim.sub', uid::text, true);
  perform set_config('request.jwt.claims', json_build_object('sub', uid, 'role', 'authenticated')::text, true);
  execute 'set local role authenticated';
end $$;

create function pg_temp.act_as_owner() returns void language plpgsql as $$
begin
  execute 'reset role';
  perform set_config('request.jwt.claim.sub', '', true);
  perform set_config('request.jwt.claims', '', true);
end $$;

create temp table t_ids (k text primary key, id bigint);
grant select, insert, update on t_ids to authenticated;
insert into t_ids select 'w5', id from public.employees where employee_no = 'demo-worker5';
insert into t_ids select 'w6', id from public.employees where employee_no = 'demo-worker6';
insert into t_ids select 'w8', id from public.employees where employee_no = 'demo-worker8';
create function pg_temp.id(p_k text) returns bigint language sql stable as $$ select id from t_ids where k = p_k $$;


-- ===========================================================================
-- 1. 구조
-- ===========================================================================
select pg_temp.expect((select count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace
                       where n.nspname = 'public' and c.relname in ('job_grades', 'employee_grade_history')
                         and c.relrowsecurity) = 2, '1-1 새 테이블 2개 RLS 켜짐');
select pg_temp.expect((select string_agg(name || ':' || max_step, ',' order by sort_order) from public.job_grades)
                      = '사원:10,대리:10,팀장:10,부장:10', '1-2 직무급 기준표 4개');
select pg_temp.expect(not exists (select 1 from public.employees where grade is null or step is null),
                      '1-3 모든 직원에 직무급·단계 있음');
select pg_temp.expect(exists (select 1 from public.employees where step_since is null)
                      and exists (select 1 from public.employees where step_since is not null),
                      '1-4 단계 적용일: 입력·빈칸 두 경우 모두 있음');
select pg_temp.expect(not exists (select 1 from information_schema.columns
                                  where table_name = 'employee_grade_history' and column_name ~ 'score|평가'),
                      '1-5 이력에 평가 점수 열 없음');

-- 검사용 상태를 소유자 권한으로 맞춘다 (rollback 으로 되돌아감)
update public.employees set hire_date = date '2020-03-01', grade = '사원', step = 3, grade_since = date '2020-03-01',
       step_since = date '2022-03-01'          -- 다음 승급 가능일 2025-03-01 (3년 규칙, 07)
 where id = pg_temp.id('w6');
update public.employees set grade = '사원', step = 2, grade_since = null, step_since = null
 where id = pg_temp.id('w5');


-- ===========================================================================
-- 2. 근로자: 본인 이력만 조회, 변경·직접 수정·이력 추가 불가
-- ===========================================================================
select pg_temp.act_as('demo-worker6');
select pg_temp.expect((select count(*) from public.job_grades) = 4, '2-1 근로자도 기준표 조회');
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '정기승급', '사원', 4, current_date, '근속 3년 충족')$q$, pg_temp.id('w6')),
  '2-2 근로자: 본인 단계 변경 함수 호출 거부');
select pg_temp.expect_blocked(format('update public.employees set step = 9 where id = %s', pg_temp.id('w6')),
  '2-3 근로자: 본인 단계 직접 수정 거부');
select pg_temp.expect_blocked(format(
  $q$insert into public.employee_grade_history (employee_id, change_type, effective_date, reason_code)
     values (%s, '조정', current_date, '기타')$q$, pg_temp.id('w6')),
  '2-4 근로자: 이력 직접 추가 거부');


-- ===========================================================================
-- 3. 기관 관리자(demo-org2, HQ.B.B1): 범위 안 변경, 범위 밖 거부, 직접 수정 거부
-- ===========================================================================
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked(format('update public.employees set step = 4 where id = %s', pg_temp.id('w6')),
  '3-1 관리자도 단계 직접 수정 거부 (변경 함수로만)');
select pg_temp.expect_blocked(format('update public.employees set step_since = current_date where id = %s', pg_temp.id('w6')),
  '3-2 관리자도 적용일 직접 수정 거부');
select pg_temp.expect_blocked(format(
  $q$insert into public.employee_grade_history (employee_id, change_type, effective_date, reason_code)
     values (%s, '조정', current_date, '기타')$q$, pg_temp.id('w6')),
  '3-3 관리자도 이력 직접 추가 거부');

-- 정기승급: 단계 3 → 4, 단계 적용일 = 적용일, 이력 1건
select public.change_employee_grade(pg_temp.id('w6'), '정기승급', '사원', 4, app.today_kst(), '근속 3년 충족');
select pg_temp.expect((select step = 4 and step_since = app.today_kst() and grade = '사원'
                       from public.employees where id = pg_temp.id('w6')), '3-4 정기승급: 단계·단계 적용일 바뀜');
select pg_temp.expect((select count(*) = 1 and bool_and(change_type = '정기승급' and from_step = 3 and to_step = 4
                                                        and processed_by = app.app_user_id())
                       from public.employee_grade_history where employee_id = pg_temp.id('w6') and processed_at = now()),
                      '3-5 정기승급: 이력 1건 (이전·이후 단계, 처리자)');

-- 승급보류: 단계·적용일 그대로, 이력만
select public.change_employee_grade(pg_temp.id('w6'), '승급보류', null, null, app.today_kst(), '휴직');
select pg_temp.expect((select step = 4 and step_since = app.today_kst() from public.employees where id = pg_temp.id('w6')),
                      '3-6 승급보류: 단계·적용일 그대로');
select pg_temp.expect((select count(*) from public.employee_grade_history where employee_id = pg_temp.id('w6')
                       and processed_at = now()) = 2,
                      '3-7 승급보류: 이력만 1건 추가');

-- 승진: 대리 1단계, 두 적용일 = 적용일
select public.change_employee_grade(pg_temp.id('w6'), '승진', '대리', 1, app.today_kst() + 1, '승진 결정');
select pg_temp.expect((select grade = '대리' and step = 1 and grade_since = app.today_kst() + 1 and step_since = app.today_kst() + 1
                       from public.employees where id = pg_temp.id('w6')), '3-8 승진: 직무급·단계·두 적용일 바뀜');

-- 규칙 위반은 거부
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '정기승급', '대리', 11, app.today_kst() + 30, '근속 3년 충족')$q$, pg_temp.id('w6')),
  '3-9 최대 단계 초과 거부');
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '승진', '사원', 1, app.today_kst() + 30, '승진 결정')$q$, pg_temp.id('w6')),
  '3-10 낮은 직무급으로 승진 거부');
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '정기승급', '대리', 2, app.today_kst() + 30, '평가결과')$q$, pg_temp.id('w6')),
  '3-11 변경 유형에 맞지 않는 사유 거부');
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '조정', '대리', 2, date '2000-01-01', '입력 오류 정정')$q$, pg_temp.id('w6')),
  '3-12 입사일 이전 적용일 거부');
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '최초등록', '대리', 1, app.today_kst(), '시스템 도입 등록', app.today_kst())$q$, pg_temp.id('w6')),
  '3-13 적용일이 이미 있으면 최초등록 거부');

-- 적용일이 빈 직원: 최초등록만 가능, 처음 채우면 '최초등록' 이력
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '정기승급', '사원', 3, app.today_kst(), '근속 3년 충족')$q$, pg_temp.id('w5')),
  '3-14 적용일 빈 직원: 정기승급 거부 (최초등록 먼저)');
select public.change_employee_grade(pg_temp.id('w5'), '최초등록', '사원', 2,
                                    (select hire_date + 365 from public.employees where id = pg_temp.id('w5')),
                                    '시스템 도입 등록',
                                    (select hire_date from public.employees where id = pg_temp.id('w5')));
select pg_temp.expect((select grade_since = hire_date and step_since = hire_date + 365 and step = 2
                       from public.employees where id = pg_temp.id('w5')), '3-15 최초등록: 두 적용일 채움');
select pg_temp.expect((select change_type from public.employee_grade_history where employee_id = pg_temp.id('w5')
                       and processed_at = now()) = '최초등록',
                      '3-16 최초등록 이력');

-- 범위 밖 (demo-worker8, HQ.B.B2)
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '승급보류', null, null, app.today_kst(), '휴직')$q$, pg_temp.id('w8')),
  '3-17 범위 밖 직원 변경 거부');

-- 이력 수정·삭제 불가 (정책 없음 → 0행 또는 거부)
select pg_temp.expect_blocked(format('update public.employee_grade_history set to_step = 9 where employee_id = %s', pg_temp.id('w6')),
  '3-18 이력 수정 불가');
select pg_temp.expect_blocked(format('delete from public.employee_grade_history where employee_id = %s', pg_temp.id('w6')),
  '3-19 이력 삭제 불가');


-- ===========================================================================
-- 4. 조회 범위
-- ===========================================================================
select pg_temp.act_as('demo-worker6');
select pg_temp.expect((select count(*) from public.employee_grade_history where processed_at = now()) = 3
                      and not exists (select 1 from public.employee_grade_history where employee_id <> pg_temp.id('w6')),
                      '4-1 근로자: 본인 이력만 3건');
select pg_temp.act_as('demo-worker5');
select pg_temp.expect((select count(*) from public.employee_grade_history where processed_at = now()) = 1
                      and not exists (select 1 from public.employee_grade_history where employee_id <> pg_temp.id('w5')),
                      '4-2 다른 근로자: 본인 이력만 (이번 시험 1건)');
select pg_temp.act_as('demo-hq');
select pg_temp.expect(not exists (select 1 from public.employee_grade_history where employee_id = pg_temp.id('w6')),
                      '4-3 관리 범위 밖 관리자(demo-hq, 본부 self): 이력 안 보임');
select pg_temp.act_as('demo-admin');
select pg_temp.expect((select count(*) from public.employee_grade_history
                       where employee_id in (pg_temp.id('w5'), pg_temp.id('w6')) and processed_at = now()) = 4,
                      '4-4 시스템 관리자: 조회 가능');
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked($q$update public.job_grades set max_step = 12 where name = '사원'$q$,
                              '4-5 기관 관리자: 기준표 수정 불가');


-- ===========================================================================
-- 5. 로그기록: 바뀐 항목 이름만, 값 없음
-- ===========================================================================
select pg_temp.act_as_owner();
select pg_temp.expect((select count(*) from public.audit_log
                       where action = '직무급·단계 변경' and target_id in (pg_temp.id('w5')::text, pg_temp.id('w6')::text)
                         and at >= now()) = 4, '5-1 변경마다 로그기록 1건 (4건)');
select pg_temp.expect(not exists (
  select 1 from public.audit_log
  where action = '직무급·단계 변경' and at >= now()
    and (detail ?| array['before', 'after', 'step', 'grade', 'reason_code']
         or detail::text ~ '대리|사원|휴직|승진 결정')),
  '5-2 로그기록에 값(직무급·단계·사유) 없음');
select pg_temp.expect((select detail -> 'changed' from public.audit_log
                       where action = '직무급·단계 변경' and target_id = pg_temp.id('w6')::text and at >= now()
                       order by id limit 1) = '["step", "step_since"]'::jsonb,
                      '5-3 바뀐 항목 이름만 기록');
select pg_temp.expect_blocked(format('delete from public.employee_grade_history where employee_id = %s', pg_temp.id('w6')),
  '5-4 소유자 권한으로도 이력 삭제 불가');

do $$ begin raise notice '=== 모든 검사 통과. 아래 rollback 으로 테스트 중 변경은 모두 되돌립니다 ==='; end $$;
select 'test_grades: 모든 검사 통과 (rollback 으로 변경 없음)' as expect;

rollback;
