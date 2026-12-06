-- =============================================================================
-- 한마음ON  sql/tests/test_community_member_org.sql  —  운영자 가입자 현황(소속 기관) 검증 (12 적용 후)
--
-- * 01~12 를 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 커뮤니티·회원·로그기록에 아무것도 남지 않는다.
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
grant select on t_ids to anon;                                                  -- 2-6 비로그인 검사에서 번호를 읽도록
create function pg_temp.id(p_k text) returns bigint language sql stable as $$ select id from t_ids where k = p_k $$;
create function pg_temp.uid(p_no text) returns uuid language sql stable security definer as $$
  select user_id from public.employees where employee_no = p_no $$;

-- demo-worker6(B-1) 이 B기관 범위 비공개 커뮤니티 개설, demo-worker5(B-1) 신청·승인, demo-worker8(B-2) 신청
select pg_temp.act_as('demo-worker6');
insert into public.communities (name, is_private, scope_org_id)
values ('시험 가입자 현황', true, (select id from public.organizations where path = 'HQ.B'));
insert into t_ids select 'c', id from public.communities where name = '시험 가입자 현황';
select pg_temp.act_as('demo-worker5');
insert into public.community_members (community_id, user_id, role, status) values (pg_temp.id('c'), auth.uid(), '회원', '신청');
select pg_temp.act_as('demo-worker8');
insert into public.community_members (community_id, user_id, role, status) values (pg_temp.id('c'), auth.uid(), '회원', '신청');
select pg_temp.act_as('demo-worker6');
update public.community_members set status = '승인'
 where community_id = pg_temp.id('c') and user_id = pg_temp.uid('demo-worker5');   -- 운영자는 직원 표를 못 보므로 도우미로


-- ===========================================================================
-- 1. 운영자: 가린 이름·소속 기관·역할·상태·가입일
-- ===========================================================================
select pg_temp.expect((select count(*) from public.community_member_list(pg_temp.id('c'))) = 3,
                      '1-1 운영자: 운영자·승인 회원·신청 3명');
select pg_temp.expect((select bool_and(org_name is not null) from public.community_member_list(pg_temp.id('c'))),
                      '1-2 모든 행에 소속 기관 이름');
select pg_temp.expect((select count(*) filter (where org_name = 'B-1기관') = 2 and count(*) filter (where org_name = 'B-2기관') = 1
                       from public.community_member_list(pg_temp.id('c'))), '1-3 기관별 인원');
select pg_temp.expect(not exists (select 1 from public.community_member_list(pg_temp.id('c'))
                                  where masked_name !~ '\*' or masked_name like '시연근로자%'), '1-4 이름은 가림');
select pg_temp.expect((select count(*) filter (where role = '운영자') = 1 and count(*) filter (where status = '신청') = 1
                       from public.community_member_list(pg_temp.id('c'))), '1-5 역할·상태');


-- ===========================================================================
-- 2. 운영자가 아니면 거부 (회원·비회원·관리자)
-- ===========================================================================
select pg_temp.act_as('demo-worker5');                                          -- 승인 회원
select pg_temp.expect_blocked(format('select * from public.community_member_list(%s)', pg_temp.id('c')),
                              '2-1 일반 회원은 가입자 현황을 볼 수 없음');
select pg_temp.act_as('demo-worker8');                                          -- 신청자
select pg_temp.expect_blocked(format('select * from public.community_member_list(%s)', pg_temp.id('c')),
                              '2-2 신청자는 볼 수 없음');
select pg_temp.act_as('demo-worker7');                                          -- 비회원
select pg_temp.expect_blocked(format('select * from public.community_member_list(%s)', pg_temp.id('c')),
                              '2-3 비회원은 볼 수 없음');
select pg_temp.act_as('demo-org1');                                             -- 관리자
select pg_temp.expect_blocked(format('select * from public.community_member_list(%s)', pg_temp.id('c')),
                              '2-4 관리자 권한으로도 볼 수 없음');
select pg_temp.act_as('demo-admin');
select pg_temp.expect_blocked(format('select * from public.community_member_list(%s)', pg_temp.id('c')),
                              '2-5 시스템 관리자도 볼 수 없음');
select pg_temp.act_as_owner();
set local role anon;
select pg_temp.expect_blocked(format('select * from public.community_member_list(%s)', pg_temp.id('c')),
                              '2-6 비로그인 불가');
reset role;

do $$ begin raise notice '=== 모든 검사 통과. 아래 rollback 으로 테스트 중 변경은 모두 되돌립니다 ==='; end $$;
select 'test_community_member_org: 모든 검사 통과 (rollback 으로 변경 없음)' as expect;

rollback;
