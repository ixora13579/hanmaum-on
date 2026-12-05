-- =============================================================================
-- 한마음ON  sql/tests/test_step_rules.sql  —  승급 주기·보류 후 재검토·평가 등급 검증 (07_step_rules.sql 적용 후)
--
-- * 01~07 을 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 직원 값·이력·평가 등급·로그기록에 아무것도 남지 않는다.
-- * 날짜는 실행일(app.today_kst()) 기준으로 계산해 언제 실행해도 같은 결과가 나온다.
-- * 실패하면 'FAIL: …' 예외로 멈춘다. 끝까지 가면 마지막에 expect 열 하나짜리 결과가 나온다.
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
insert into t_ids select 'dw', id from public.employees where employee_no = 'demo-worker';
insert into t_ids select 'w7', id from public.employees where employee_no = 'demo-worker7';

create temp table t_day (d date);
grant select on t_day to authenticated;
insert into t_day select app.today_kst();
create function pg_temp.today() returns date language sql stable as $$ select d from t_day $$;


-- ===========================================================================
-- 1. 구조
-- ===========================================================================
select pg_temp.expect((select bool_and(step_interval_years = 3 and hold_review_years = 1) from public.job_grades),
                      '1-1 기준표 승급 주기 3년·보류 후 재검토 1년');
select pg_temp.expect_blocked($q$update public.job_grades set step_interval_years = 11 where name = '사원'$q$,
                              '1-2 승급 주기 범위(1~10) 밖 거부');
select pg_temp.expect_blocked($q$update public.job_grades set hold_review_years = 6 where name = '사원'$q$,
                              '1-3 재검토 주기 범위(1~5) 밖 거부');
select pg_temp.expect(app.grade_reason_ok('정기승급', '근속 3년 충족') and not app.grade_reason_ok('정기승급', '근속 1년 충족'),
                      '1-4 정기승급 사유 = 근속 3년 충족');
select pg_temp.expect((select pg_get_constraintdef(oid) like '%근속 3년 충족%' and pg_get_constraintdef(oid) like '%근속 1년 충족%'
                       from pg_constraint where conrelid = 'public.employee_grade_history'::regclass
                         and contype = 'c' and pg_get_constraintdef(oid) like '%reason_code%'),
                      '1-5 이력 사유 코드 제약: 새 코드 + 구 규정 사유(근속 1년 충족) 보존');
select pg_temp.expect((select relrowsecurity from pg_class where oid = 'public.employee_evaluations'::regclass),
                      '1-6 평가 등급 테이블 RLS 켜짐');
select pg_temp.expect(not exists (select 1 from pg_policies where tablename = 'employee_evaluations' and cmd = 'DELETE'),
                      '1-7 평가 등급 삭제 정책 없음');
select pg_temp.expect(not exists (select 1 from information_schema.columns where table_name = 'employee_evaluations'
                                  and column_name ~ 'score|comment|content|memo|note|body'),
                      '1-8 점수·평가 내용·코멘트 열 없음');
select pg_temp.expect_blocked(format($q$insert into public.employee_evaluations (employee_id, eval_year, rating)
                                      values (%s, 2020, 'E')$q$, pg_temp.id('w5')), '1-9 S·A·B·C·D 밖 등급 거부');


-- 구 규정 사유: 기존 이력으로는 남을 수 있지만(제약 허용), 새로 저장할 때는 거부
select set_config('app.grade_change', 'on', true);
insert into public.employee_grade_history (employee_id, change_type, from_grade, to_grade, from_step, to_step,
                                           effective_date, reason_code)
select pg_temp.id('w8'), '정기승급', grade, grade, step, step, hire_date, '근속 1년 충족'
from public.employees where id = pg_temp.id('w8');
select set_config('app.grade_change', 'off', true);
select pg_temp.expect(exists (select 1 from public.employee_grade_history
                              where employee_id = pg_temp.id('w8') and reason_code = '근속 1년 충족'),
                      '1-10 구 규정 사유 이력은 제약상 보존 가능');

-- 정기승급 시연 직원: demo-worker9 (demo-org1 범위, 이력 없음이면 다음 승급 가능일 지남 + 2025년 B)
select pg_temp.expect(
  (select app.next_step_date(e.id) <= pg_temp.today()
          and (select rating from public.employee_evaluations v where v.employee_id = e.id and v.eval_year = 2025) = 'B'
          and app.org_path(e.org_id) like 'HQ.B.%'
     from public.employees e where e.employee_no = 'demo-worker9')
  or exists (select 1 from public.employee_grade_history h join public.employees e on e.id = h.employee_id
             where e.employee_no = 'demo-worker9'),
  '1-11 정기승급 시연 직원 demo-worker9: 다음 승급 가능일 지남 + 2025년 B (B기관 범위)');


-- ===========================================================================
-- 2. 다음 승급 가능일 = max(현 단계 적용일 + 3년, 마지막 보류 적용일 + 1년)
-- ===========================================================================
-- 검사용 상태 (소유자 권한, rollback 으로 되돌아감)
update public.employees set hire_date = pg_temp.today() - 3650, grade = '사원', step = 1,
       grade_since = pg_temp.today() - 3650, step_since = pg_temp.today() - interval '2 years'
 where id = pg_temp.id('w5');
update public.employees set hire_date = pg_temp.today() - 3650, grade = '사원', step = 1,
       grade_since = pg_temp.today() - 3650, step_since = pg_temp.today() - interval '4 years'
 where id = pg_temp.id('dw');
update public.employees set hire_date = pg_temp.today() - 3650, grade = '대리', step = 1,
       grade_since = pg_temp.today() - 3650, step_since = pg_temp.today() - interval '4 years'
 where id = pg_temp.id('w7');
-- w7: 현 단계 적용일 전의 보류(세지 않음)와 6개월 전 보류(셈)
select set_config('app.grade_change', 'on', true);
insert into public.employee_grade_history (employee_id, change_type, from_grade, to_grade, from_step, to_step,
                                           effective_date, reason_code)
select pg_temp.id('w7'), '승급보류', '대리', '대리', 1, 1, d, '평가결과'
from (values ((pg_temp.today() - interval '4 years' - interval '1 day')::date),
             ((pg_temp.today() - interval '6 months')::date)) v(d);
select set_config('app.grade_change', 'off', true);

select pg_temp.expect(app.next_step_date(pg_temp.id('w5')) = (pg_temp.today() + interval '1 year')::date,
                      '2-1 현 단계 적용일 + 3년');
select pg_temp.expect(app.next_step_date(pg_temp.id('dw')) = (pg_temp.today() - interval '1 year')::date,
                      '2-2 3년 지난 직원은 이미 가능');
select pg_temp.expect(app.next_step_date(pg_temp.id('w7')) = (pg_temp.today() + interval '6 months')::date,
                      '2-3 보류 후 1년 (현 단계 적용일 이전 보류는 세지 않음)');
select pg_temp.expect(app.next_step_date(pg_temp.id('w6')) is null or
                      (select step_since is not null from public.employees where id = pg_temp.id('w6')),
                      '2-4 현 단계 적용일이 비면 null');

select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '정기승급', '사원', 2, pg_temp.today(), '근속 3년 충족')$q$, pg_temp.id('w5')),
  '2-5 3년 안 됨: 정기승급 거부');
do $$
begin
  perform public.change_employee_grade(pg_temp.id('w5'), '정기승급', '사원', 2, pg_temp.today(), '근속 3년 충족');
  raise exception 'FAIL: 2-6 거부되어야 함';
exception when others then
  if sqlerrm not like '다음 승급 가능일(' || to_char(pg_temp.today() + interval '1 year', 'YYYY-MM-DD') || ') 이후에 정기승급할 수 있습니다' then
    raise exception 'FAIL: 2-6 안내 문구가 다름: %', sqlerrm;
  end if;
  raise notice 'PASS: 2-6 안내 문구 "다음 승급 가능일(YYYY-MM-DD) 이후에 정기승급할 수 있습니다"';
end $$;
select public.change_employee_grade(pg_temp.id('w5'), '조정', '사원', 2, pg_temp.today(), '입력 오류 정정');
select pg_temp.expect((select step = 2 and step_since = pg_temp.today() from public.employees where id = pg_temp.id('w5')),
                      '2-7 예외는 조정으로 처리');

select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '정기승급', '사원', 3, pg_temp.today(), '근속 3년 충족')$q$, pg_temp.id('dw')),
  '2-8 정기승급은 한 단계씩만');
select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '정기승급', '사원', 2, pg_temp.today(), '근속 1년 충족')$q$, pg_temp.id('dw')),
  '2-8b 구 규정 사유(근속 1년 충족)로 새로 저장 거부');
select public.change_employee_grade(pg_temp.id('dw'), '정기승급', '사원', 2, pg_temp.today(), '근속 3년 충족');
select pg_temp.expect((select step = 2 and step_since = pg_temp.today() from public.employees where id = pg_temp.id('dw')),
                      '2-9 3년 지난 직원 정기승급');
select pg_temp.expect(app.next_step_date(pg_temp.id('dw')) = (pg_temp.today() + interval '3 years')::date,
                      '2-10 승급 후 다음 가능일 = 새 적용일 + 3년');

select pg_temp.expect_blocked(format(
  $q$select public.change_employee_grade(%s, '정기승급', '대리', 2, pg_temp.today(), '근속 3년 충족')$q$, pg_temp.id('w7')),
  '2-11 보류 후 1년 안 됨: 정기승급 거부');
select public.change_employee_grade(pg_temp.id('w7'), '정기승급', '대리', 2,
                                    (pg_temp.today() + interval '6 months')::date, '근속 3년 충족');
select pg_temp.expect((select step = 2 from public.employees where id = pg_temp.id('w7')),
                      '2-12 보류 후 1년 되는 날 정기승급');

-- 주기는 기준표 값을 읽는다 (단협으로 바뀌는 경우)
select pg_temp.act_as_owner();
update public.job_grades set step_interval_years = 2 where name = '사원';
select pg_temp.expect(app.next_step_date(pg_temp.id('dw')) = (pg_temp.today() + interval '2 years')::date,
                      '2-13 기준표 승급 주기를 바꾸면 다음 가능일도 바뀜');


-- ===========================================================================
-- 3. 평가 등급 RLS
-- ===========================================================================
insert into public.employee_evaluations (employee_id, eval_year, rating)
values (pg_temp.id('w8'), 2019, 'B'), (pg_temp.id('w5'), 2019, 'A');
select pg_temp.act_as('demo-org2');
insert into public.employee_evaluations (employee_id, eval_year, rating) values (pg_temp.id('w5'), 2018, 'B');
select pg_temp.expect((select entered_by = app.app_user_id() from public.employee_evaluations
                       where employee_id = pg_temp.id('w5') and eval_year = 2018), '3-1 관리자 입력, 입력자 = 본인');
update public.employee_evaluations set rating = 'D' where employee_id = pg_temp.id('w5') and eval_year = 2019;
select pg_temp.expect((select rating = 'D' and entered_by = app.app_user_id() from public.employee_evaluations
                       where employee_id = pg_temp.id('w5') and eval_year = 2019), '3-2 관리자 수정, 입력자 갱신');
select pg_temp.expect_blocked(format($q$insert into public.employee_evaluations (employee_id, eval_year, rating)
                                      values (%s, 2018, 'A')$q$, pg_temp.id('w5')), '3-3 같은 연도 중복 거부');
select pg_temp.expect_blocked(format($q$update public.employee_evaluations set eval_year = 2017
                                      where employee_id = %s and eval_year = 2018$q$, pg_temp.id('w5')), '3-4 연도 변경 거부');
select pg_temp.expect_blocked(format('delete from public.employee_evaluations where employee_id = %s', pg_temp.id('w5')),
                              '3-5 삭제 불가');
select pg_temp.expect(not exists (select 1 from public.employee_evaluations where employee_id = pg_temp.id('w8')),
                      '3-6 범위 밖 직원 등급 안 보임');
select pg_temp.expect_blocked(format($q$insert into public.employee_evaluations (employee_id, eval_year, rating)
                                      values (%s, 2018, 'A')$q$, pg_temp.id('w8')), '3-7 범위 밖 직원 입력 거부');
select pg_temp.expect_blocked(format($q$update public.employee_evaluations set rating = 'S' where employee_id = %s$q$,
                                     pg_temp.id('w8')), '3-8 범위 밖 직원 수정 거부');

select pg_temp.act_as('demo-admin');
select pg_temp.expect((select count(*) from public.employee_evaluations) = 0, '3-9 시스템 관리자: 개인별 등급 0건');
select pg_temp.expect_blocked(format($q$insert into public.employee_evaluations (employee_id, eval_year, rating)
                                      values (%s, 2017, 'A')$q$, pg_temp.id('w5')), '3-10 시스템 관리자 입력 거부');
select pg_temp.expect_blocked($q$update public.employee_evaluations set rating = 'S'$q$, '3-11 시스템 관리자 수정 불가');

select pg_temp.act_as('demo-hq');
select pg_temp.expect(not exists (select 1 from public.employee_evaluations where employee_id = pg_temp.id('w5')),
                      '3-12 관리 범위 밖 관리자(demo-hq) 안 보임');

select pg_temp.act_as('demo-worker5');
select pg_temp.expect((select count(*) from public.employee_evaluations where employee_id = pg_temp.id('w5')) >= 3
                      and not exists (select 1 from public.employee_evaluations where employee_id <> pg_temp.id('w5')),
                      '3-13 근로자: 본인 등급만');
select pg_temp.expect_blocked(format($q$insert into public.employee_evaluations (employee_id, eval_year, rating)
                                      values (%s, 2016, 'S')$q$, pg_temp.id('w5')), '3-14 근로자 본인 입력 거부');
select pg_temp.expect_blocked($q$update public.employee_evaluations set rating = 'S'$q$, '3-15 근로자 본인 수정 불가');

select pg_temp.act_as_owner();
set local role anon;
select pg_temp.expect_blocked('select 1 from public.employee_evaluations', '3-16 비로그인 조회 불가');
reset role;


-- ===========================================================================
-- 4. 로그기록: "평가 등급 입력/수정", 등급 값 없음
-- ===========================================================================
select pg_temp.expect((select count(*) from public.audit_log where action = '평가 등급 입력' and at >= now()
                       and actor_id is not null) = 1, '4-1 관리자 입력 1건 기록');
select pg_temp.expect((select count(*) from public.audit_log where action = '평가 등급 수정' and at >= now()) = 1,
                      '4-2 수정 1건 기록');
select pg_temp.expect(not exists (
  select 1 from public.audit_log
  where action like '평가 등급%' and at >= now()
    and (detail - 'employee_id' - 'eval_year' - 'changed' <> '{}'::jsonb or detail -> 'changed' <> '["rating"]'::jsonb)),
  '4-3 로그기록에 등급 값 없음 (직원 id·연도·바뀐 항목 이름만)');
update public.employee_evaluations set rating = rating where employee_id = pg_temp.id('w5') and eval_year = 2018;
select pg_temp.expect((select count(*) from public.audit_log where action = '평가 등급 수정' and at >= now()) = 1,
                      '4-4 값이 같으면 기록하지 않음');

do $$ begin raise notice '=== 모든 검사 통과. 아래 rollback 으로 테스트 중 변경은 모두 되돌립니다 ==='; end $$;
select 'test_step_rules: 모든 검사 통과 (rollback 으로 변경 없음)' as expect;

rollback;
