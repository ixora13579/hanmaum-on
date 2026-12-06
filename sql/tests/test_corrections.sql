-- =============================================================================
-- 한마음ON  sql/tests/test_corrections.sql  —  정정 취소·파일 무효·공고 정리 검증 (10 적용 후)
--
-- * 01~10 을 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 이력·직원 값·증명서·로그기록에 아무것도 남지 않는다.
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
create function pg_temp.id(p_k text) returns bigint language sql stable as $$ select id from t_ids where k = p_k $$;
create function pg_temp.p(p_k text, p_n int) returns text language sql stable as $$
  select pg_temp.id(p_k)::text || '/0000001' || p_n || '-0000-4000-8000-000000000000.pdf' $$;
create function pg_temp.can_see(p_path text) returns boolean language sql stable as $$
  select exists (select 1 from storage.objects where bucket_id = 'certificates' and name = p_path) $$;
create temp table t_audit0 as select coalesce(max(id), 0) as id from public.audit_log;
grant select on t_audit0 to authenticated;
insert into t_ids select 'w7', id from public.employees where employee_no = 'demo-worker7';


-- ===========================================================================
-- 1. 직무급·단계 이력 정정 취소
-- ===========================================================================
-- 준비: demo-worker7 을 사원 1단계(단계 적용일 4년 전)로 두고 관리자가 두 번 바꾼다 (정기승급 → 승급보류)
select pg_temp.act_as_owner();
update public.employees set hire_date = app.today_kst() - 3650, grade = '사원', step = 1,
       grade_since = app.today_kst() - 3650, step_since = (app.today_kst() - interval '4 years')::date
 where id = pg_temp.id('w7');
select pg_temp.act_as('demo-org2');
insert into t_ids values ('h1', null), ('h2', null);
update t_ids set id = public.change_employee_grade(pg_temp.id('w7'), '정기승급', '사원', 2, app.today_kst(), '근속 3년 충족')
 where k = 'h1';
update t_ids set id = public.change_employee_grade(pg_temp.id('w7'), '승급보류', null, null, app.today_kst(), '평가결과')
 where k = 'h2';
select pg_temp.expect((select before_step_since = (app.today_kst() - interval '4 years')::date and after_step_since = app.today_kst()
                       from public.employee_grade_history where id = pg_temp.id('h1')), '1-1 이력에 변경 전후 적용일 저장');
select pg_temp.expect_blocked(format($q$select public.cancel_grade_history(%s, '실수')$q$, pg_temp.id('h2')),
                              '1-2 기관 관리자는 정정 취소 불가');
select pg_temp.expect_blocked($q$select * from public.correction_lookup_grade('demo-worker7')$q$, '1-3 기관 관리자는 정정 조회 불가');

select pg_temp.act_as('demo-admin');
select pg_temp.expect((select count(*) = 2 and bool_or(can_cancel and history_id = pg_temp.id('h2'))
                              and not bool_or(can_cancel and history_id = pg_temp.id('h1'))
                       from public.correction_lookup_grade('demo-worker7')), '1-4 사번으로 찾기: 그 직원 이력만, 최근 것만 취소 가능');
select pg_temp.expect_blocked(format($q$select public.cancel_grade_history(%s, '실수')$q$, pg_temp.id('h1')),
                              '1-5 가장 최근 이력부터만 취소');
select pg_temp.expect_blocked(format($q$select public.cancel_grade_history(%s, '  ')$q$, pg_temp.id('h2')), '1-6 사유 필수');
select public.cancel_grade_history(pg_temp.id('h2'), '평가결과 입력 착오');
select public.cancel_grade_history(pg_temp.id('h1'), '승급일 착오');
select pg_temp.expect((select count(*) = 2 and bool_and(cancelled_at is not null and cancelled_by = app.app_user_id())
                       from public.employee_grade_history where id in (pg_temp.id('h1'), pg_temp.id('h2'))),
                      '1-7 취소된 이력은 지우지 않고 표시');
select pg_temp.act_as_owner();
select pg_temp.expect((select grade = '사원' and step = 1 and step_since = (app.today_kst() - interval '4 years')::date
                              and grade_since = app.today_kst() - 3650
                       from public.employees where id = pg_temp.id('w7')), '1-8 직원 값이 최초 값으로 되돌아감');
select pg_temp.expect(app.next_step_date(pg_temp.id('w7')) = (app.today_kst() - interval '1 year')::date,
                      '1-9 취소된 승급보류는 다음 승급 가능일 계산에서 빠짐');
select pg_temp.expect_blocked(format($q$select public.cancel_grade_history(%s, 'x')$q$, pg_temp.id('h1')),
                              '1-10 이미 취소된 이력은 다시 취소 불가');
select pg_temp.expect_blocked(format($q$update public.employee_grade_history set reason_code = '기타' where id = %s$q$, pg_temp.id('h1')),
                              '1-11 이력 내용 수정 불가 (소유자 권한으로도)');
select pg_temp.expect_blocked(format($q$update public.employee_grade_history set cancel_reason = '바꿈' where id = %s$q$, pg_temp.id('h1')),
                              '1-12 정정 사유도 직접 수정 불가');
select pg_temp.expect_blocked(format($q$delete from public.employee_grade_history where id = %s$q$, pg_temp.id('h1')),
                              '1-13 이력 삭제 불가');

-- 10 이전 방식 이력(변경 전 적용일 없음) 정정: 그 이력이 바꾼 적용일은 비운다
select set_config('app.grade_change', 'on', true);
update public.employees set step = 3, step_since = app.today_kst() where id = pg_temp.id('w7');
insert into public.employee_grade_history (employee_id, change_type, from_grade, to_grade, from_step, to_step, effective_date, reason_code)
values (pg_temp.id('w7'), '정기승급', '사원', '사원', 2, 3, app.today_kst(), '근속 1년 충족');
insert into t_ids select 'old', max(id) from public.employee_grade_history where employee_id = pg_temp.id('w7');
select set_config('app.grade_change', 'off', true);
select pg_temp.act_as('demo-admin');
select public.cancel_grade_history(pg_temp.id('old'), '구 규정 착오');
select pg_temp.act_as_owner();
select pg_temp.expect((select step = 2 and step_since is null and grade_since = app.today_kst() - 3650
                       from public.employees where id = pg_temp.id('w7')),
                      '1-14 10 이전 이력 정정: 단계는 되돌리고 바뀐 단계 적용일은 비움 (적용일 미입력)');


-- ===========================================================================
-- 2. 증명서 파일 무효
-- ===========================================================================
create temp table t_txt (k text primary key, v text);
grant select, insert on t_txt to authenticated;
select pg_temp.act_as('demo-worker6');
insert into public.certificate_requests (employee_id, cert_type, purpose, copies)
values (app.my_employee_id(), '재직증명서', '시험10', 1), (app.my_employee_id(), '경력증명서', '시험10b', 1);
insert into t_ids select 'c', min(id) from public.certificate_requests where purpose like '시험10%' and created_at = now();
insert into t_ids select 'c2', max(id) from public.certificate_requests where purpose like '시험10%' and created_at = now();
select pg_temp.act_as('demo-org2');
insert into storage.objects (bucket_id, name, owner_id) values
  ('certificates', pg_temp.p('c', 1), auth.uid()::text), ('certificates', pg_temp.p('c', 2), auth.uid()::text),
  ('certificates', pg_temp.p('c2', 1), auth.uid()::text), ('certificates', pg_temp.p('c2', 2), auth.uid()::text);
select public.attach_certificate_file(pg_temp.id('c'), pg_temp.p('c', 1), repeat('1', 64));
update public.certificate_requests set status = '발급' where id = pg_temp.id('c');
select public.attach_certificate_file(pg_temp.id('c2'), pg_temp.p('c2', 1), repeat('3', 64));
insert into t_txt select 'no', issue_no from public.certificate_requests where id = pg_temp.id('c');
insert into t_txt select 'no2', 'C2-' || pg_temp.id('c2');

select pg_temp.expect_blocked(format($q$select public.void_certificate_file(%s, '착오')$q$, pg_temp.id('c')),
                              '2-1 기관 관리자는 무효 처리 불가');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set file_voided_at = now(), file_void_reason = 'x'
                                       where id = %s$q$, pg_temp.id('c')), '2-2 무효 표시 직접 수정 불가');
select pg_temp.expect_blocked($q$select * from public.correction_lookup_certificate('X')$q$, '2-3 기관 관리자는 정정 조회 불가');

select pg_temp.act_as('demo-admin');
select pg_temp.expect(not exists (select 1 from public.certificate_requests where id = pg_temp.id('c')),
                      '2-4 시스템 관리자는 증명서 목록을 직접 볼 수 없음 (개인 상세 원칙)');
select pg_temp.expect((select count(*) = 1 and bool_and(has_file and file_voided_at is null and request_id = pg_temp.id('c'))
                       from public.correction_lookup_certificate((select v from t_txt where k = 'no'))),
                      '2-5 발급번호로 찾은 그 1건만 돌려줌');
select pg_temp.expect_blocked(format($q$select public.void_certificate_file(%s, '')$q$, pg_temp.id('c')), '2-6 무효 사유 필수');
select public.void_certificate_file(pg_temp.id('c'), '다른 직원 파일을 잘못 올림');
select pg_temp.expect_blocked(format($q$select public.void_certificate_file(%s, '다시')$q$, pg_temp.id('c')),
                              '2-7 이미 무효인 파일은 다시 무효 처리 불가');
select pg_temp.expect(not pg_temp.can_see(pg_temp.p('c', 1)), '2-8 시스템 관리자도 파일 자체는 볼 수 없음');

select pg_temp.act_as('demo-worker6');
select pg_temp.expect(not pg_temp.can_see(pg_temp.p('c', 1)), '2-9 직원은 무효 파일을 내려받을 수 없음');
select pg_temp.act_as('demo-org2');
select pg_temp.expect(pg_temp.can_see(pg_temp.p('c', 1)), '2-10 담당자는 확인용으로 볼 수 있음');
-- 재발급하면 새 파일은 유효, 무효였던 이전 파일은 이력에 무효 표시로 남음
select public.reissue_certificate(pg_temp.id('c'), pg_temp.p('c', 2), repeat('2', 64));
select pg_temp.expect((select file_path = pg_temp.p('c', 2) and file_voided_at is null and issue_no ~ '-R1$'
                       from public.certificate_requests where id = pg_temp.id('c')), '2-11 재발급하면 새 파일 유효');
select pg_temp.expect((select voided_at is not null and void_reason = '다른 직원 파일을 잘못 올림'
                       from public.certificate_file_history where request_id = pg_temp.id('c')), '2-12 이전 파일은 이력에 무효로 남음');
select pg_temp.act_as('demo-worker6');
select pg_temp.expect(pg_temp.can_see(pg_temp.p('c', 2)) and not pg_temp.can_see(pg_temp.p('c', 1)),
                      '2-13 직원: 새 파일은 받고, 무효였던 이전 파일은 못 받음');

-- 발급 전 파일이 무효면 'PDF 내려받기'는 발급 불가, 다시 올리면 발급 가능
select pg_temp.act_as_owner();
update public.certificate_requests set file_voided_at = now(), file_void_reason = '시험' where id = pg_temp.id('c2');
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set status = '발급' where id = %s$q$, pg_temp.id('c2')),
                              '2-14 무효 파일로는 발급 불가');
select public.attach_certificate_file(pg_temp.id('c2'), pg_temp.p('c2', 2), repeat('4', 64));
update public.certificate_requests set status = '발급' where id = pg_temp.id('c2');
select pg_temp.expect((select status = '발급' and file_voided_at is null from public.certificate_requests where id = pg_temp.id('c2')),
                      '2-15 다시 올리면 무효 표시가 지워지고 발급 가능');


-- ===========================================================================
-- 3. 로그기록: 행위와 대상 번호만, 로그기록은 계속 수정·삭제 불가
-- ===========================================================================
select pg_temp.act_as_owner();
select pg_temp.expect((select count(*) from public.audit_log where id > (select id from t_audit0)
                       and action in ('정정 대상 조회', '직무급·단계 이력 정정 취소', '증명서 파일 무효')) >= 6,
                      '3-1 조회·정정 취소·무효가 로그기록에 남음');
select pg_temp.expect(not exists (select 1 from public.audit_log where id > (select id from t_audit0)
                                  and action in ('정정 대상 조회', '직무급·단계 이력 정정 취소', '증명서 파일 무효')
                                  and detail <> '{}'::jsonb), '3-2 사유·값 없이 행위와 대상 번호만');
select pg_temp.expect_blocked('update public.audit_log set action = action where id = (select max(id) from public.audit_log)',
                              '3-3 로그기록 수정 불가');
select pg_temp.expect_blocked('delete from public.audit_log where id = (select max(id) from public.audit_log)',
                              '3-4 로그기록 삭제 불가');


-- ===========================================================================
-- 4. 공고 정리
-- ===========================================================================
select pg_temp.expect(not exists (select 1 from public.notices where title like '%전의면%'), '4-1 실제 뉴스 제목 공고 없음');
select pg_temp.expect(exists (select 1 from public.notices where title = '[산안위] 2026년 4분기 산업안전보건위원회 개최 결과(가상)'
                              and type = '산안위' and link_url is null), '4-2 산안위 가상 공고');

do $$ begin raise notice '=== 모든 검사 통과. 아래 rollback 으로 테스트 중 변경은 모두 되돌립니다 ==='; end $$;
select 'test_corrections: 모든 검사 통과 (rollback 으로 변경 없음)' as expect;

rollback;
