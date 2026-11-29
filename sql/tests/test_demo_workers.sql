-- =============================================================================
-- 한마음ON  sql/tests/test_demo_workers.sql  —  가상 근로자 RLS·연가 기능 검증 (읽기 전용 결과)
--
-- * 01~05 를 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 시드·관리자 데이터·로그기록에 아무것도 남지 않는다.
-- * 시연 계정(auth.users)이 연결돼 있어야 한다. 없으면 첫 단계에서 이유를 알려 주고 멈춘다.
-- * 각 검사는 실패하면 'FAIL: …' 예외로 멈추고, 통과하면 NOTICE 'PASS: …' 를 남긴다.
-- * 로그인한 사용자 흉내: role authenticated + request.jwt.claim.sub (Supabase auth.uid() 가 읽는 값)
-- =============================================================================

begin;

-- ---------------------------------------------------------------------------
-- 도우미 (pg_temp: 이 세션에서만 존재)
-- ---------------------------------------------------------------------------
create function pg_temp.expect(ok boolean, msg text) returns void language plpgsql as $$
begin
  if ok is distinct from true then
    raise exception 'FAIL: %', msg;
  end if;
  raise notice 'PASS: %', msg;
end $$;

-- 실행이 거부되거나(RLS·트리거 예외) 0행만 바뀌면 PASS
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

-- 해당 사번의 로그인 사용자로 전환
create function pg_temp.act_as(p_employee_no text) returns void language plpgsql as $$
declare uid uuid;
begin
  execute 'reset role';
  select user_id into uid from public.employees where employee_no = p_employee_no;
  if uid is null then
    raise exception 'FAIL: % 의 로그인 계정이 연결되지 않았습니다. 계정 생성 후 04·05 시드를 다시 실행하세요', p_employee_no;
  end if;
  perform set_config('request.jwt.claim.sub', uid::text, true);
  perform set_config('request.jwt.claims', json_build_object('sub', uid, 'role', 'authenticated')::text, true);
  execute 'set local role authenticated';
end $$;

create function pg_temp.act_as_admin_sql() returns void language plpgsql as $$
begin
  execute 'reset role';
  perform set_config('request.jwt.claim.sub', '', true);
  perform set_config('request.jwt.claims', '', true);
end $$;

-- 기존 demo-worker 상태 스냅샷 (테스트 전후 비교용)
create temp table snap_before as
select (select count(*) from public.leave_requests r join public.employees e on e.id = r.employee_id
        where e.employee_no = 'demo-worker') as dw_requests,
       (select count(*) from public.leave_transactions t join public.employees e on e.id = t.employee_id
        where e.employee_no = 'demo-worker') as dw_tx,
       (select user_id from public.employees where employee_no = 'demo-worker') as dw_user,
       (select count(*) from public.employees where employee_no like 'demo-worker%') as workers;
grant select on snap_before to authenticated;

-- 테스트용 id 보관 (타인 id 는 관리자 권한일 때 미리 읽어 둔다)
create temp table t_ids (k text primary key, id bigint);
grant all on t_ids to authenticated;
insert into t_ids select 'w5', id from public.employees where employee_no = 'demo-worker5';
insert into t_ids select 'w20', id from public.employees where employee_no = 'demo-worker20';


-- ===========================================================================
-- 0. 준비 상태
-- ===========================================================================
select pg_temp.expect((select workers from snap_before) = 21, '0-1 demo-worker + demo-worker1~20 = 21명');
select pg_temp.expect(
  (select count(distinct user_id) from public.employees where employee_no like 'demo-worker%' and user_id is not null)
  = (select count(*) from public.employees where employee_no like 'demo-worker%' and user_id is not null),
  '0-2 계정 중복 연결 없음');
select pg_temp.expect(
  not exists (select 1 from pg_class c join pg_namespace n on n.oid = c.relnamespace
              where n.nspname = 'public' and c.relkind = 'r' and not c.relrowsecurity),
  '0-3 public 모든 테이블 RLS 활성화');


-- ===========================================================================
-- 1~2. 근로자 본인 인사정보·연가 잔여·이력 조회 (demo-worker6: B-1기관, 15일, 승인 전 취소 1건)
-- ===========================================================================
select pg_temp.act_as('demo-worker6');

select pg_temp.expect((select count(*) from public.employees) = 1, '1-1 직원 조회 = 본인 1행');
select pg_temp.expect((select employee_no from public.employees) = 'demo-worker6', '1-2 본인 행만 보임');
select pg_temp.expect(public.my_profile() ->> 'employee_no' = 'demo-worker6'
                      and public.my_profile() ->> 'org_path' = 'HQ.B.B1', '1-3 my_profile() 본인 기관 HQ.B.B1');
select pg_temp.expect(jsonb_array_length(public.my_profile() -> 'grants') = 0, '1-4 관리자 권한 없음');
select pg_temp.expect((public.my_leave_balance(2026) ->> 'remaining')::numeric = 15
                      and (public.my_leave_balance(2026) ->> 'pending')::numeric = 0, '2-1 잔여 15일, 대기 0일');
select pg_temp.expect((select count(*) from public.leave_transactions) = 1
                      and (select transaction_type from public.leave_transactions) = '발생', '2-2 거래 이력 = 발생 1건');
select pg_temp.expect((select count(*) from public.leave_requests) = 1
                      and (select status from public.leave_requests) = '취소', '2-3 신청 이력 = 승인 전 취소 1건');


-- ===========================================================================
-- 3. 연가 신청 → 승인 → 승인 후 취소, 승인 전 본인 취소, 초과 신청 차단
-- ===========================================================================

-- 3-1 신청 (상태는 트리거가 '신청'으로 강제)
with x as (
  insert into public.leave_requests (employee_id, start_date, end_date, days, memo, status)
  values (app.my_employee_id(), '2026-12-09', '2026-12-10', 2, '테스트', '승인')
  returning id
)
insert into t_ids select 'req1', id from x;
select pg_temp.expect((select status from public.leave_requests where id = (select id from t_ids where k = 'req1')) = '신청',
                      '3-1 본인 신청 → 상태 신청(승인 요청값 무시)');
select pg_temp.expect((public.my_leave_balance(2026) ->> 'pending')::numeric = 2
                      and (public.my_leave_balance(2026) ->> 'remaining')::numeric = 15, '3-2 신청 후 대기 2일, 잔여 그대로 15일');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = %L where id = %s', '승인', (select id from t_ids where k = 'req1')),
  '3-3 본인 셀프 승인 차단');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, start_date, end_date, days) values (%s, %L, %L, 14)',
         (select id from public.employees), '2026-12-14', '2026-12-31'),
  '3-4 잔여 초과 신청 차단 (15 - 대기 2 < 14)');

-- 3-5 관할 관리자(demo-org2) 승인 → '사용' 거래
select pg_temp.act_as('demo-org2');
update public.leave_requests set status = '승인' where id = (select id from t_ids where k = 'req1');
select pg_temp.expect((select approver_id from public.leave_requests where id = (select id from t_ids where k = 'req1')) = app.app_user_id(),
                      '3-5 관할 관리자 승인, 처리자 자동 기록');
select pg_temp.expect((select count(*) from public.leave_transactions
                       where source_id = (select id from t_ids where k = 'req1') and transaction_type = '사용' and days = -2) = 1,
                      '3-6 승인 → 사용(-2) 거래 1건');

select pg_temp.act_as('demo-worker6');
select pg_temp.expect((public.my_leave_balance(2026) ->> 'remaining')::numeric = 13
                      and (public.my_leave_balance(2026) ->> 'pending')::numeric = 0, '3-7 승인 후 잔여 13일 반영');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = %L where id = %s', '취소', (select id from t_ids where k = 'req1')),
  '3-8 승인된 건은 본인이 취소 불가');

-- 3-9 관리자 승인 후 취소 → '취소'(+2) 거래
select pg_temp.act_as('demo-org2');
update public.leave_requests set status = '취소' where id = (select id from t_ids where k = 'req1');
select pg_temp.expect((select count(*) from public.leave_transactions
                       where source_id = (select id from t_ids where k = 'req1') and transaction_type = '취소' and days = 2) = 1,
                      '3-9 승인 후 취소 → 취소(+2) 거래 1건');

select pg_temp.act_as('demo-worker6');
select pg_temp.expect((public.my_leave_balance(2026) ->> 'remaining')::numeric = 15, '3-10 취소 후 잔여 15일 복원 (테스트 전과 같음)');
select pg_temp.expect((select coalesce(sum(days), 0) from public.leave_transactions
                       where source_id = (select id from t_ids where k = 'req1')) = 0, '3-11 사용·취소 거래 합 0 (정합성)');

-- 3-12 재실행·중복 방지: 취소된 건을 다시 승인하거나, 같은 거래를 또 만들 수 없음
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = %L where id = %s', '승인', (select id from t_ids where k = 'req1')),
  '3-12 취소된 신청 재승인 차단');
select pg_temp.act_as_admin_sql();
select pg_temp.expect_blocked(
  format('insert into public.leave_transactions (employee_id, leave_year, transaction_type, days, source_id) values (%s, 2026, %L, -2, %s)',
         (select id from public.employees where employee_no = 'demo-worker6'), '사용', (select id from t_ids where k = 'req1')),
  '3-13 같은 신청의 사용 거래 중복 생성 차단 (고유 인덱스)');

-- 3-14 승인 전 본인 취소 → 거래 없음
select pg_temp.act_as('demo-worker6');
with x as (
  insert into public.leave_requests (employee_id, start_date, end_date, half_day, days)
  values (app.my_employee_id(), '2026-12-11', '2026-12-11', '오전', 0.5) returning id
)
insert into t_ids select 'req2', id from x;
update public.leave_requests set status = '취소' where id = (select id from t_ids where k = 'req2');
select pg_temp.expect((select status from public.leave_requests where id = (select id from t_ids where k = 'req2')) = '취소'
                      and not exists (select 1 from public.leave_transactions where source_id = (select id from t_ids where k = 'req2')),
                      '3-14 승인 전 본인 취소(반차), 거래 미생성');
select pg_temp.expect((public.my_leave_balance(2026) ->> 'remaining')::numeric = 15
                      and (public.my_leave_balance(2026) ->> 'pending')::numeric = 0, '3-15 테스트 전후 잔여·대기 동일');


-- ===========================================================================
-- 4. 타 근로자 개인정보 접근 차단 (demo-worker6 → 같은 기관 demo-worker5, 기존 demo-worker)
-- ===========================================================================
select pg_temp.expect(not exists (select 1 from public.employees where employee_no in ('demo-worker5', 'demo-worker')),
                      '4-1 같은 기관 동료 인사정보 안 보임');
select pg_temp.expect((select count(distinct employee_id) from public.leave_requests) = 1
                      and (select count(distinct employee_id) from public.leave_transactions) = 1
                      and (select count(distinct employee_id) from public.leave_entitlements) = 1,
                      '4-2 연가 신청·거래·발생은 본인 것만');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, start_date, end_date, days) values (%s, %L, %L, 1)',
         (select id from t_ids where k = 'w5'), '2026-12-15', '2026-12-15'),
  '4-3 타인 명의 신청 차단');
select pg_temp.expect_blocked(
  'update public.employees set name = ''변경'' where employee_no = ''demo-worker5''', '4-4 타인 인사정보 수정 차단');
select pg_temp.expect_blocked(
  'update public.employees set job_type = ''변경'' where employee_no = ''demo-worker6''', '4-5 본인 인사정보도 직접 수정 불가');
select pg_temp.expect((select count(*) from public.shifts) = 0, '4-6 타인 근무표 안 보임');


-- ===========================================================================
-- 5. 관리자 전용 데이터 접근 차단 (근로자)
-- ===========================================================================
select pg_temp.expect((select count(*) from public.headcount_quotas) = 0, '5-1 정원(인력현황) 0건');
select pg_temp.expect((select count(*) from public.audit_log) = 0, '5-2 로그기록 0건');
select pg_temp.expect((select count(*) from public.role_grants) = 0, '5-3 권한 목록 0건');
select pg_temp.expect((select count(*) from public.leave_compensation_rules) = 0, '5-4 연가보상 기준 0건');
select pg_temp.expect_blocked(
  'insert into public.role_grants (user_id, area, scope_path, scope_mode) values (auth.uid(), ''인사복무'', ''HQ.B.B1'', ''self'')',
  '5-5 권한 셀프 부여 차단');
select pg_temp.expect_blocked(
  'insert into public.notices (type, title, display_name) values (''일반'', ''테스트'', ''x'')', '5-6 공고 작성 차단');
select pg_temp.expect_blocked(
  'insert into public.headcount_quotas (org_id, job_type, year, quota) values ((select id from public.organizations where path = ''HQ.B.B1''), ''조리원'', 2026, 9)',
  '5-7 정원 입력 차단');
select pg_temp.expect_blocked('delete from public.audit_log', '5-8 로그기록 삭제 차단');

-- 퇴직자(demo-worker20): 계정은 남아도 연가·업무 데이터는 보이지 않음
select pg_temp.act_as('demo-worker20');
select pg_temp.expect(public.my_profile() is null and public.my_leave_balance(2026) is null,
                      '5-9 퇴직자 프로필·연가 조회 불가');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, start_date, end_date, days) values (%s, %L, %L, 1)',
         (select id from t_ids where k = 'w20'), '2026-12-15', '2026-12-15'),
  '5-10 퇴직자 연가 신청 차단');


-- ===========================================================================
-- 6. 관리자 역할별 범위 (04 시드 + 05 시드 기준)
-- ===========================================================================
select pg_temp.act_as('demo-org2');   -- 2차 기관 HQ.B.B1 self
select pg_temp.expect((select count(*) from public.employees) = 7, '6-1 demo-org2: B-1기관 직원 7명');
select pg_temp.expect(not exists (select 1 from public.employees e join public.organizations o on o.id = e.org_id
                                  where o.path <> 'HQ.B.B1'), '6-2 demo-org2: 상위·형제 기관 안 보임');
select pg_temp.expect((select count(*) from public.audit_log) = 0, '6-3 demo-org2: 로그기록 안 보임');
select pg_temp.expect_blocked(
  'update public.employees set org_id = (select id from public.organizations where path = ''HQ.B.B2'') where employee_no = ''demo-worker7''',
  '6-4 demo-org2: 전보 차단');

select pg_temp.act_as('demo-org1');   -- 1차 기관 HQ.B subtree
select pg_temp.expect((select count(*) from public.employees) = 15, '6-5 demo-org1: B·B-1·B-2 직원 15명');
select pg_temp.expect(not exists (select 1 from public.employees where employee_no in ('demo-worker10', 'demo-worker1')),
                      '6-6 demo-org1: 다른 1차 기관·본부 안 보임');
select pg_temp.expect((select count(*) from public.leave_requests r join public.employees e on e.id = r.employee_id
                       where e.employee_no = 'demo-worker9' and r.status = '신청') = 1, '6-7 demo-org1: 관할(B-2) 대기 신청 조회');

select pg_temp.act_as('demo-hq');     -- 본부 HQ self
select pg_temp.expect((select count(*) from public.employees) = 4, '6-8 demo-hq: 본부 직원 4명');
select pg_temp.expect(not exists (select 1 from public.employees where employee_no = 'demo-worker3'), '6-9 demo-hq: 하위 기관 안 보임');

select pg_temp.act_as('demo-admin');  -- 시스템 HQ subtree
select pg_temp.expect((select count(*) from public.employees) = 35, '6-10 demo-admin: 전체 직원 35명');
select pg_temp.expect((select count(*) from public.audit_log) > 0, '6-11 demo-admin: 로그기록 조회');
select pg_temp.expect_blocked(
  'update public.leave_requests set status = ''반려'' where status = ''신청''', '6-12 demo-admin: 연차 승인·반려 불가(매트릭스 ✕)');
select pg_temp.expect_blocked(
  'update public.role_grants set memo = ''x'' where user_id = auth.uid()', '6-13 demo-admin: 본인 권한 변경 차단');


-- ===========================================================================
-- 7. 비로그인(anon)·기존 demo-worker 보존
-- ===========================================================================
select pg_temp.act_as_admin_sql();
set local role anon;
-- anon 에는 테이블 권한이 없으므로 '권한 없음' 거부 또는 0행이면 통과
select pg_temp.expect_blocked('select 1 from public.employees', '7-1 비로그인: 직원 조회 불가');
select pg_temp.expect_blocked('select 1 from public.leave_requests', '7-1 비로그인: 연가 조회 불가');
reset role;
select pg_temp.expect(
  (select count(*) from public.leave_requests r join public.employees e on e.id = r.employee_id where e.employee_no = 'demo-worker')
    = (select dw_requests from snap_before)
  and (select count(*) from public.leave_transactions t join public.employees e on e.id = t.employee_id where e.employee_no = 'demo-worker')
    = (select dw_tx from snap_before)
  and (select user_id from public.employees where employee_no = 'demo-worker') is not distinct from (select dw_user from snap_before),
  '7-2 기존 demo-worker 신청·거래·계정 연결 변화 없음');

do $$ begin raise notice '=== 모든 검사 통과. 아래 rollback 으로 테스트 중 변경은 모두 되돌립니다 ==='; end $$;

rollback;
