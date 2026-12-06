-- =============================================================================
-- 한마음ON  sql/tests/test_demo_workers.sql  —  가상 근로자 RLS·연가·복무 신청·계정 분리 검증 (읽기 전용 결과)
--
-- * 01~05 를 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 시드·관리자 데이터·로그기록에 아무것도 남지 않는다.
-- * 시연 계정(auth.users)이 연결돼 있어야 한다. 없으면 첫 단계에서 이유를 알려 주고 멈춘다.
-- * 각 검사는 실패하면 'FAIL: …' 예외로 멈추고, 통과하면 NOTICE 'PASS: …' 를 남긴다.
-- * 로그인한 사용자 흉내: role authenticated + request.jwt.claim.sub (Supabase auth.uid() 가 읽는 값)
-- * 브라우저 시연으로 신청·승인 기록이 쌓인 DB 에서도 돌아가도록, 잔여·대기 일수는 시작 시점 값(r0·p0)과의
--   차이로 검사한다.
-- * 실행 날짜가 달라도 같은 결과가 나오도록, 사전 신청에 쓰는 날짜는 실행일 기준 다음 평일 W1·W2 로 계산한다
--   (기준일 = DB 가 사전·사후를 판정하는 app.today_kst(), 토·일요일과 holidays 의 공휴일 제외).
--   사후 신청 검사는 과거 날짜(2026-11-02)를 그대로 쓴다. 시드 연가가 2026년분이므로 W1·W2 가 2026년이어야 한다(0-4).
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
  select coalesce((select user_id from public.employees where employee_no = p_employee_no),
                  (select user_id from public.officials where official_no = p_employee_no)) into uid;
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
-- 시작 시점 숫자 (demo-worker6 의 2026년 잔여 r0, 대기 p0)
create temp table t_num (k text primary key, v numeric);
grant all on t_num to authenticated;
create function pg_temp.n(p_k text) returns numeric language sql as $$ select v from t_num where k = p_k $$;
create function pg_temp.remaining() returns numeric language sql as $$
  select (public.my_leave_balance(2026) ->> 'remaining')::numeric $$;
create function pg_temp.pending() returns numeric language sql as $$
  select (public.my_leave_balance(2026) ->> 'pending')::numeric $$;

-- 테스트 날짜: 실행일(app.today_kst()) 다음 평일 2일 W1·W2 (주말·공휴일 제외), 사후 신청용 과거 날짜
create temp table t_day (k text primary key, d date);
grant all on t_day to authenticated;
do $$
declare
  v_d date := app.today_kst();
  v_n integer := 0;
begin
  while v_n < 2 loop
    v_d := v_d + 1;
    if extract(isodow from v_d) < 6
       and not exists (select 1 from public.holidays h where h.date = v_d and h.is_public_holiday) then
      v_n := v_n + 1;
      insert into t_day values ('w' || v_n, v_d);
    end if;
  end loop;
  insert into t_day values ('past', date '2026-11-02');
  raise notice '테스트 기준일 %, 사전 신청 날짜 W1 %, W2 %', app.today_kst(),
    (select d from t_day where k = 'w1'), (select d from t_day where k = 'w2');
end $$;
create function pg_temp.d(p_k text) returns date language sql as $$ select d from t_day where k = p_k $$;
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
select pg_temp.expect(
  extract(year from pg_temp.d('w1')) = 2026 and extract(year from pg_temp.d('w2')) = 2026
  and pg_temp.d('past') < app.today_kst() and pg_temp.d('w1') > app.today_kst(),
  '0-4 테스트 날짜 준비: W1·W2 는 실행일 이후 2026년 평일, 사후 신청 날짜는 실행일 이전');


-- ===========================================================================
-- 1~2. 근로자 본인 인사정보·연가 잔여·이력 조회 (demo-worker6: B-1기관, 2026년 발생 15일)
-- ===========================================================================
select pg_temp.act_as('demo-worker6');
insert into t_num values ('r0', pg_temp.remaining()), ('p0', pg_temp.pending());

select pg_temp.expect((select count(*) from public.employees) = 1, '1-1 직원 조회 = 본인 1행');
select pg_temp.expect((select employee_no from public.employees) = 'demo-worker6', '1-2 본인 행만 보임');
select pg_temp.expect(public.my_profile() ->> 'employee_no' = 'demo-worker6'
                      and public.my_profile() ->> 'org_path' = 'HQ.B.B1', '1-3 my_profile() 본인 기관 HQ.B.B1');
select pg_temp.expect(jsonb_array_length(public.my_profile() -> 'grants') = 0, '1-4 관리자 권한 없음');
select pg_temp.expect(pg_temp.n('r0') = (select sum(days) from public.leave_transactions where leave_year = 2026),
                      '2-1 잔여일수 = 본인 2026년 거래 합계');
select pg_temp.expect(exists (select 1 from public.leave_transactions where transaction_type = '발생' and leave_year = 2026
                              and days = 15)
                      and (select count(distinct employee_id) from public.leave_transactions) = 1,
                      '2-2 거래 이력: 본인 것만, 2026년 발생 15일 포함');
select pg_temp.expect(exists (select 1 from public.leave_requests where start_date = '2026-10-12' and status = '취소'),
                      '2-3 시드의 승인 전 취소 신청(2026-10-12) 조회');


-- ===========================================================================
-- 3. 연가 신청 → 승인 → 승인 후 취소, 승인 전 본인 취소, 초과 신청 차단
-- ===========================================================================

-- 3-1 신청 (상태는 트리거가 '신청'으로 강제)
with x as (
  insert into public.leave_requests (employee_id, start_date, end_date, days, memo, status)
  values (app.my_employee_id(), pg_temp.d('w1'), pg_temp.d('w2'), 2, '테스트', '승인')
  returning id
)
insert into t_ids select 'req1', id from x;
select pg_temp.expect((select status from public.leave_requests where id = (select id from t_ids where k = 'req1')) = '신청',
                      '3-1 본인 신청 → 상태 신청(승인 요청값 무시)');
select pg_temp.expect(pg_temp.pending() = pg_temp.n('p0') + 2 and pg_temp.remaining() = pg_temp.n('r0'),
                      '3-2 신청 후 대기 +2일, 잔여 그대로');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = %L where id = %s', '승인', (select id from t_ids where k = 'req1')),
  '3-3 본인 셀프 승인 차단');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, start_date, end_date, days) values (%s, %L, %L, %s)',
         (select id from public.employees), pg_temp.d('w1'), pg_temp.d('w2'),
         floor(pg_temp.remaining() - pg_temp.pending()) + 1),
  '3-4 잔여 초과 신청 차단 (신청 가능 일수 + 1일)');

-- 3-5 관할 관리자(demo-org2) 승인 → '사용' 거래
select pg_temp.act_as('demo-org2');
update public.leave_requests set status = '승인' where id = (select id from t_ids where k = 'req1');
select pg_temp.expect((select approver_id from public.leave_requests where id = (select id from t_ids where k = 'req1')) = app.app_user_id(),
                      '3-5 관할 관리자 승인, 처리자 자동 기록');
select pg_temp.expect((select count(*) from public.leave_transactions
                       where source_id = (select id from t_ids where k = 'req1') and transaction_type = '사용' and days = -2) = 1,
                      '3-6 승인 → 사용(-2) 거래 1건');

select pg_temp.act_as('demo-worker6');
select pg_temp.expect(pg_temp.remaining() = pg_temp.n('r0') - 2 and pg_temp.pending() = pg_temp.n('p0'),
                      '3-7 승인 후 잔여 -2일 반영');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = %L where id = %s', '취소', (select id from t_ids where k = 'req1')),
  '3-8 승인된 건은 본인이 취소 불가');

-- 3-9 관리자 승인 후 취소(사유 필수) → '취소'(+2) 거래
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = %L where id = %s', '승인취소', (select id from t_ids where k = 'req1')),
  '3-9a 승인 후 취소는 사유 없으면 차단');
update public.leave_requests set status = '승인취소', decision_reason = '테스트 사유'
where id = (select id from t_ids where k = 'req1');
select pg_temp.expect((select count(*) from public.leave_transactions
                       where source_id = (select id from t_ids where k = 'req1') and transaction_type = '취소' and days = 2) = 1,
                      '3-9 승인 후 취소 → 취소(+2) 거래 1건');

select pg_temp.act_as('demo-worker6');
select pg_temp.expect(pg_temp.remaining() = pg_temp.n('r0'), '3-10 취소 후 잔여 복원 (테스트 전과 같음)');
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
  values (app.my_employee_id(), pg_temp.d('w2'), pg_temp.d('w2'), '오전', 0.5) returning id
)
insert into t_ids select 'req2', id from x;
update public.leave_requests set status = '취소' where id = (select id from t_ids where k = 'req2');
select pg_temp.expect((select status from public.leave_requests where id = (select id from t_ids where k = 'req2')) = '취소'
                      and not exists (select 1 from public.leave_transactions where source_id = (select id from t_ids where k = 'req2')),
                      '3-14 승인 전 본인 취소(반차), 거래 미생성');
select pg_temp.expect(pg_temp.remaining() = pg_temp.n('r0') and pg_temp.pending() = pg_temp.n('p0'),
                      '3-15 테스트 전후 잔여·대기 동일');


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
         (select id from t_ids where k = 'w5'), pg_temp.d('w1'), pg_temp.d('w1')),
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
         (select id from t_ids where k = 'w20'), pg_temp.d('w1'), pg_temp.d('w1')),
  '5-10 퇴직자 연가 신청 차단');


-- ===========================================================================
-- 6. 관리자 역할별 범위 (04 시드 + 05 시드 기준)
-- ===========================================================================
select pg_temp.act_as('demo-org2');   -- 2차 기관 HQ.B.B1 self
select pg_temp.expect((select count(*) from public.employees) = 6, '6-1 demo-org2: B-1기관 근로자 6명 (관리자 계정 제외)');
select pg_temp.expect(not exists (select 1 from public.employees e join public.organizations o on o.id = e.org_id
                                  where o.path <> 'HQ.B.B1'), '6-2 demo-org2: 상위·형제 기관 안 보임');
select pg_temp.expect((select count(*) from public.audit_log) = 0, '6-3 demo-org2: 로그기록 안 보임');
select pg_temp.expect_blocked(
  'update public.employees set org_id = (select id from public.organizations where path = ''HQ.B.B2'') where employee_no = ''demo-worker7''',
  '6-4 demo-org2: 전보 차단');

select pg_temp.act_as('demo-org1');   -- 1차 기관 HQ.B subtree
select pg_temp.expect((select count(*) from public.employees) = 13, '6-5 demo-org1: B·B-1·B-2 근로자 13명');
select pg_temp.expect(not exists (select 1 from public.employees where employee_no in ('demo-worker10', 'demo-worker1')),
                      '6-6 demo-org1: 다른 1차 기관·본부 안 보임');
select pg_temp.expect(exists (select 1 from public.leave_requests r join public.employees e on e.id = r.employee_id
                              where e.employee_no = 'demo-worker9'),
                      '6-7 demo-org1: 관할(B-2) 근로자 신청 조회');

select pg_temp.act_as('demo-hq');     -- 본부 HQ self
select pg_temp.expect((select count(*) from public.employees) = 3, '6-8 demo-hq: 본부 근로자 3명');
select pg_temp.expect(not exists (select 1 from public.employees where employee_no = 'demo-worker3'), '6-9 demo-hq: 하위 기관 안 보임');

select pg_temp.act_as('demo-admin');  -- 시스템 HQ subtree
select pg_temp.expect((select count(*) from public.employees) = 31, '6-10 demo-admin: 전체 근로자 31명');
select pg_temp.expect((select count(*) from public.audit_log) > 0, '6-11 demo-admin: 로그기록 조회');
select pg_temp.expect_blocked(
  'update public.leave_requests set status = ''반려'' where status = ''신청''', '6-12 demo-admin: 연차 승인·반려 불가(매트릭스 ✕)');
select pg_temp.expect_blocked(
  'update public.role_grants set memo = ''x'' where user_id = auth.uid()', '6-13 demo-admin: 본인 권한 변경 차단');


-- ===========================================================================
-- 8. 관리자·근로자 계정 분리, 복무 신청 통합 규칙 (설계서 4.1, 5.2.7)
-- ===========================================================================
select pg_temp.act_as_admin_sql();
select pg_temp.expect(
  not exists (select 1 from public.employees where employee_no in ('demo-admin', 'demo-hq', 'demo-org1', 'demo-org2'))
  and (select count(*) from public.officials where official_no in ('demo-admin', 'demo-hq', 'demo-org1', 'demo-org2')) = 4,
  '8-1 관리자 4명은 officials 에만 있음 (근로자 명부·연가 데이터 없음)');
select pg_temp.expect_blocked(
  format('insert into public.role_grants (user_id, area, scope_path, scope_mode) values (%L, ''인사복무'', ''HQ.B.B1'', ''self'')',
         (select user_id from public.employees where employee_no = 'demo-worker6')),
  '8-2 근로자 계정에는 관리자 권한 부여 불가 (SQL Editor 에서도)');
select pg_temp.expect_blocked(
  format('update public.officials set user_id = %L where official_no = ''demo-org2''',
         (select user_id from public.employees where employee_no = 'demo-worker6')),
  '8-3 근로자 계정을 관리자 계정에 연결 불가');

-- 관리자 계정: 개인 연가 기능 없음, 대리 등록 불가
select pg_temp.act_as('demo-org2');
select pg_temp.expect(public.my_profile() ->> 'account_type' = 'official'
                      and public.my_profile() -> 'employee_id' = 'null'::jsonb
                      and public.my_leave_balance(2026) is null,
                      '8-4 demo-org2: 관리자 프로필, 개인 연가 잔여 없음');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, start_date, end_date, days) values (%s, %L, %L, 1)',
         (select id from public.employees where employee_no = 'demo-worker6'), pg_temp.d('w1'), pg_temp.d('w1')),
  '8-5 관리자의 근로자 대리 신청 차단');

select pg_temp.act_as('demo-worker6');
select pg_temp.expect(public.my_profile() ->> 'account_type' = 'worker', '8-6 demo-worker6: 근로자 프로필');

-- 사후 신청: 사유 필수, 사후로 자동 판정
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, start_date, end_date, days) values (%s, %L, %L, 1)',
         (select id from public.employees), pg_temp.d('past'), pg_temp.d('past')),
  '8-7 사후 신청 사유 없으면 차단');
with x as (
  insert into public.leave_requests (employee_id, start_date, end_date, days, late_reason)
  values (app.my_employee_id(), pg_temp.d('past'), pg_temp.d('past'), 1, '당일 긴급 사용') returning id
)
insert into t_ids select 'late', id from x;
select pg_temp.expect((select timing from public.leave_requests where id = (select id from t_ids where k = 'late')) = '사후',
                      '8-8 과거 사용일 → 사후 신청으로 기록');

-- 조합활동 자격, 연 한도, 장소·목적
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, request_type, start_date, end_date, days, hours, start_time, end_time, place, purpose) '
         'values (%s, ''조합활동'', %L, %L, 0, 2, ''14:00'', ''16:00'', ''회의실'', ''회의'')',
         (select id from public.employees), pg_temp.d('w1'), pg_temp.d('w1')),
  '8-9 근로시간면제자가 아니면 조합활동 신청 차단');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, request_type, start_date, end_date, days) values (%s, ''병가(유급)'', %L, %L, 31)',
         (select id from public.employees), pg_temp.d('w1'), pg_temp.d('w2')),
  '8-10 유형별 연 한도(병가 30일) 초과 차단');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, request_type, start_date, end_date, days) values (%s, ''출장'', %L, %L, 1)',
         (select id from public.employees), pg_temp.d('w1'), pg_temp.d('w1')),
  '8-11 출장은 장소·목적 없으면 차단');

select pg_temp.act_as('demo-worker7');
with x as (
  insert into public.leave_requests (employee_id, request_type, start_date, end_date, days, hours,
                                     start_time, end_time, place, purpose)
  values (app.my_employee_id(), '조합활동', pg_temp.d('w1'), pg_temp.d('w1'), 0, 2, '14:00', '16:00', 'B기관 회의실', '정기 회의')
  returning id
)
insert into t_ids select 'union', id from x;
select pg_temp.expect((select status from public.leave_requests where id = (select id from t_ids where k = 'union')) = '신청',
                      '8-12 근로시간면제자(demo-worker7) 조합활동 신청 가능');

-- 반려 사유 필수, 처리 이력
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = ''반려'' where id = %s', (select id from t_ids where k = 'union')),
  '8-13 반려 사유 없으면 차단');
update public.leave_requests set status = '반려', decision_reason = '회의 일정 재조정 필요'
where id = (select id from t_ids where k = 'union');
select pg_temp.expect(exists (select 1 from public.request_history
                              where request_id = (select id from t_ids where k = 'union') and to_status = '반려'
                                and actor_kind = '관리자' and actor_id = app.app_user_id()
                                and reason = '회의 일정 재조정 필요'),
                      '8-14 반려 처리자·사유가 처리 이력에 기록');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = ''승인'' where id = (select r.id from public.leave_requests r '
         'join public.employees e on e.id = r.employee_id where e.employee_no = ''demo-worker9'' and r.request_type = ''출장'')'),
  '8-15 demo-org2: 관할 밖(B-2) 신청 승인 불가');

-- 승인 후 취소 요청 → 관리자 승인취소 → 차감 복구
select pg_temp.act_as('demo-worker6');
with x as (
  insert into public.leave_requests (employee_id, start_date, end_date, days)
  values (app.my_employee_id(), pg_temp.d('w2'), pg_temp.d('w2'), 1) returning id
)
insert into t_ids select 'req3', id from x;
select pg_temp.act_as('demo-org2');
update public.leave_requests set status = '승인' where id = (select id from t_ids where k = 'req3');
select pg_temp.act_as('demo-worker6');
select pg_temp.expect(pg_temp.remaining() = pg_temp.n('r0') - 1, '8-16 승인 → 잔여 -1일');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = ''취소요청'' where id = %s', (select id from t_ids where k = 'req3')),
  '8-17 취소 요청은 사유 없으면 차단');
update public.leave_requests set status = '취소요청', cancel_reason = '일정 변경'
where id = (select id from t_ids where k = 'req3');
select pg_temp.expect(pg_temp.remaining() = pg_temp.n('r0') - 1, '8-18 취소요청 중에는 차감 유지');
select pg_temp.expect_blocked(
  format('update public.leave_requests set status = ''승인취소'' where id = %s', (select id from t_ids where k = 'req3')),
  '8-19 근로자는 승인취소를 직접 할 수 없음');
select pg_temp.act_as('demo-org2');
update public.leave_requests set status = '승인취소' where id = (select id from t_ids where k = 'req3');
select pg_temp.act_as('demo-worker6');
select pg_temp.expect(pg_temp.remaining() = pg_temp.n('r0'), '8-20 승인취소 → 잔여 복구');
select pg_temp.expect((select string_agg(to_status, '>' order by id) from public.request_history
                       where request_id = (select id from t_ids where k = 'req3')) = '신청>승인>취소요청>승인취소',
                      '8-21 처리 이력: 신청>승인>취소요청>승인취소');
select pg_temp.expect(not exists (select 1 from public.request_history h join public.leave_requests r on r.id = h.request_id
                                  where r.employee_id <> app.my_employee_id())
                      and (select count(*) from public.request_history) > 0,
                      '8-22 근로자는 본인 신청 이력만 보임');
select pg_temp.expect_blocked(
  format('update public.request_history set reason = ''x'' where request_id = %s', (select id from t_ids where k = 'req3')),
  '8-23 처리 이력 수정 차단');

-- 시스템 관리자: 신청 행·개인별 상세는 안 보이고 집계만 (권한 매트릭스)
select pg_temp.act_as('demo-admin');
select pg_temp.expect((select count(*) from public.leave_requests) = 0
                      and (select count(*) from public.request_history) = 0,
                      '8-24 demo-admin: 개인 신청·이력 조회 불가');
select pg_temp.expect(jsonb_array_length(public.request_stats(2026)) > 0
                      and jsonb_array_length(public.leave_usage_stats(2026)) > 0,
                      '8-25 demo-admin: 기관별 집계 통계 조회');
select pg_temp.act_as('demo-org2');
select pg_temp.expect(not exists (select 1 from jsonb_array_elements(public.request_stats(2026)) x
                                  where x ->> 'org_path' <> 'HQ.B.B1'),
                      '8-26 demo-org2: 통계도 관할 기관만');
select pg_temp.act_as('demo-worker6');
select pg_temp.expect(jsonb_array_length(public.request_stats(2026)) = 0, '8-27 근로자: 통계 없음');


-- ===========================================================================
-- 9. 사용 단위(종일·반가·시간), 증명서 발급 신청 (설계서 5.2.7, 5.2.8)
-- ===========================================================================
select pg_temp.act_as('demo-worker6');

-- 연차 시간 단위: 구분(조퇴·외출·지각) 필수, 1시간 단위, 8시간 = 1일
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, start_date, end_date, days, hours, start_time, end_time) '
         'values (%s, %L, %L, 0, 2, ''16:00'', ''18:00'')', (select id from public.employees), pg_temp.d('w1'), pg_temp.d('w1')),
  '9-1 연차 시간 단위는 조퇴·외출·지각 구분 없으면 차단');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, start_date, end_date, days, hours, start_time, end_time, time_kind) '
         'values (%s, %L, %L, 0, 1.5, ''16:00'', ''18:00'', ''조퇴'')', (select id from public.employees), pg_temp.d('w1'), pg_temp.d('w1')),
  '9-2 연차 시간 단위는 1시간 단위만');
with x as (
  insert into public.leave_requests (employee_id, start_date, end_date, days, hours, start_time, end_time, time_kind)
  values (app.my_employee_id(), pg_temp.d('w1'), pg_temp.d('w1'), 0, 2, '16:00', '18:00', '조퇴') returning id
)
insert into t_ids select 'hour', id from x;
select pg_temp.expect((select days from public.leave_requests where id = (select id from t_ids where k = 'hour')) = 0.25,
                      '9-3 연차 2시간 조퇴 → 0.25일 차감으로 저장');
select pg_temp.act_as('demo-org2');
update public.leave_requests set status = '승인' where id = (select id from t_ids where k = 'hour');
select pg_temp.act_as('demo-worker6');
select pg_temp.expect(pg_temp.remaining() = pg_temp.n('r0') - 0.25, '9-4 승인 → 잔여 -0.25일 (2시간)');

-- 반가·시간 단위 허용 여부는 유형 기준표대로
with x as (
  insert into public.leave_requests (employee_id, request_type, start_date, end_date, half_day, days)
  values (app.my_employee_id(), '공가(건강검진)', pg_temp.d('w2'), pg_temp.d('w2'), '오전', 0.5) returning id
)
insert into t_ids select 'exam', id from x;
select pg_temp.expect((select status from public.leave_requests where id = (select id from t_ids where k = 'exam')) = '신청',
                      '9-5 공가(건강검진) 오전 반가 신청 가능');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, request_type, start_date, end_date, half_day, days) '
         'values (%s, ''공가(예비군·민방위)'', %L, %L, ''오후'', 0.5)', (select id from public.employees), pg_temp.d('w2'), pg_temp.d('w2')),
  '9-6 반가가 허용되지 않는 유형(예비군·민방위)은 반가 차단');
with x as (
  insert into public.leave_requests (employee_id, request_type, start_date, end_date, days, hours, start_time, end_time, place, purpose)
  values (app.my_employee_id(), '교육', pg_temp.d('w2'), pg_temp.d('w2'), 0, 3, '14:00', '17:00', '본부 교육장', '안전 교육')
  returning id
)
insert into t_ids select 'edu', id from x;
select pg_temp.expect((select (days, hours) = (0::numeric, 3::numeric) from public.leave_requests
                       where id = (select id from t_ids where k = 'edu')),
                      '9-7 교육 시간 단위(3시간) 신청 가능, 연차 차감 없음');
select pg_temp.expect_blocked(
  format('insert into public.leave_requests (employee_id, request_type, start_date, end_date, days) values (%s, ''육아시간'', %L, %L, 1)',
         (select id from public.employees), pg_temp.d('w2'), pg_temp.d('w2')),
  '9-8 시간 단위 전용 유형(육아시간)은 종일 신청 차단');

-- 증명서: 본인 신청 → 관할 관리자 발급(발급번호 자동) / 반려(사유 필수)
with x as (
  insert into public.certificate_requests (employee_id, cert_type, purpose, submit_to, status, issue_no)
  values (app.my_employee_id(), '경력증명서', '이직 서류', '시연회사', '발급', 'FAKE-1') returning id
)
insert into t_ids select 'cert', id from x;
select pg_temp.expect((select (status, issue_no is null) = ('신청', true) from public.certificate_requests
                       where id = (select id from t_ids where k = 'cert')),
                      '9-9 증명서 신청 → 상태 신청, 발급번호 직접 지정 무시');
select pg_temp.expect_blocked(
  format('update public.certificate_requests set status = ''발급'' where id = %s', (select id from t_ids where k = 'cert')),
  '9-10 근로자 본인 발급 차단');
select pg_temp.act_as('demo-worker7');
select pg_temp.expect(not exists (select 1 from public.certificate_requests c join public.employees e on e.id = c.employee_id
                                  where e.employee_no = 'demo-worker6'), '9-11 다른 근로자 증명서 신청 안 보임');
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked(
  format('insert into public.certificate_requests (employee_id, cert_type, purpose) values (%s, ''재직증명서'', ''대리'')',
         (select id from public.employees where employee_no = 'demo-worker6')),
  '9-12 관리자 대리 신청 차단');
select pg_temp.expect_blocked(
  format('update public.certificate_requests set status = ''반려'' where id = %s', (select id from t_ids where k = 'cert')),
  '9-13 반려 사유 없으면 차단');
-- 08_certificate_files 적용 DB: 발급은 직인 스캔 PDF 를 연결해야 된다 (파일 없이 발급 차단 확인 후 연결)
do $$
declare v_path text := (select id from t_ids where k = 'cert')::text || '/00000000-0000-4000-8000-000000000001.pdf';
begin
  if to_regprocedure('public.attach_certificate_file(bigint,text,text)') is null then
    return;                                            -- 08 이전 DB: 파일 없이 발급 (예전 흐름)
  end if;
  begin
    update public.certificate_requests set status = '발급' where id = (select id from t_ids where k = 'cert');
    raise exception 'FAIL: 9-13b 파일 없이 발급되면 안 됨';
  exception when others then
    if sqlerrm like 'FAIL:%' then raise; end if;
    raise notice 'PASS: 9-13b 파일 없이 발급 차단';
  end;
  insert into storage.objects (bucket_id, name, owner_id) values ('certificates', v_path, auth.uid()::text);
  perform public.attach_certificate_file((select id from t_ids where k = 'cert'), v_path, repeat('0', 64));
end $$;
update public.certificate_requests set status = '발급' where id = (select id from t_ids where k = 'cert');
select pg_temp.expect((select issue_no ~ '^[A-Z0-9]+-[0-9]{4}-[0-9]+$' and issued_by = app.app_user_id()
                       from public.certificate_requests where id = (select id from t_ids where k = 'cert')),
                      '9-14 발급 → 발급번호·발급자 자동 기록');
select pg_temp.expect_blocked(
  format('update public.certificate_requests set purpose = ''변경'' where id = %s', (select id from t_ids where k = 'cert')),
  '9-15 발급 후 신청 내용 변경 차단');
select pg_temp.act_as('demo-org1');
select pg_temp.expect(exists (select 1 from public.certificate_requests where id = (select id from t_ids where k = 'cert')),
                      '9-16 상위 1차 기관 관리자(demo-org1) 조회 가능');
select pg_temp.act_as('demo-hq');
select pg_temp.expect(not exists (select 1 from public.certificate_requests), '9-17 관할 밖 관리자(demo-hq) 증명서 안 보임');
select pg_temp.act_as('demo-admin');
select pg_temp.expect(not exists (select 1 from public.certificate_requests), '9-18 시스템 관리자: 개인별 증명서 안 보임');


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
