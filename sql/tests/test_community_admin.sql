-- =============================================================================
-- 한마음ON  sql/tests/test_community_admin.sql  —  비공개 커뮤니티 가입 절차·운영자 관리·삭제 검증 (11 적용 후)
--
-- * 01~11 을 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 커뮤니티·회원·글·로그기록에 아무것도 남지 않는다.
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
create function pg_temp.uid(p_no text) returns uuid language sql stable security definer as $$
  select user_id from public.employees where employee_no = p_no $$;
create temp table t_audit0 as select coalesce(max(id), 0) as id from public.audit_log;
grant select on t_audit0 to authenticated;


-- ===========================================================================
-- 1. 비공개 커뮤니티 개설과 목록
-- ===========================================================================
-- demo-worker6(B-1) 가 B기관 범위 비공개 커뮤니티 개설
select pg_temp.act_as('demo-worker6');
insert into public.communities (name, description, is_private, scope_org_id)
values ('시험 비공개 노조', '시험용 (가상)', true, (select id from public.organizations where path = 'HQ.B'));
insert into t_ids select 'p', id from public.communities where name = '시험 비공개 노조';
insert into public.community_posts (community_id, title, body) values (pg_temp.id('p'), '회원 공지', '본문');
select pg_temp.expect(pg_temp.id('p') is not null, '1-1 비공개 커뮤니티 개설 (개설자 = 운영자)');

select pg_temp.act_as('demo-worker5');                                         -- B-1: 공개 범위 안
select pg_temp.expect(exists (select 1 from public.communities where id = pg_temp.id('p') and is_private),
                      '1-2 공개 범위 안 직원: 비공개 커뮤니티 행(목록)은 보임');
select pg_temp.expect(not exists (select 1 from public.community_posts where community_id = pg_temp.id('p')),
                      '1-3 승인 전에는 글이 보이지 않음 (글 읽기 규칙 그대로)');
select pg_temp.expect_blocked(format($q$insert into public.community_posts (community_id, title, body)
                                       values (%s, '몰래', 'x')$q$, pg_temp.id('p')), '1-4 승인 전 글쓰기 불가');
select pg_temp.act_as('demo-worker8');                                         -- B-2: 공개 범위(B 하위) 안
select pg_temp.expect(exists (select 1 from public.communities where id = pg_temp.id('p')), '1-5 B-2 직원도 목록은 보임');
select pg_temp.act_as('demo-worker10');                                        -- A기관: 범위 밖
select pg_temp.expect(not exists (select 1 from public.communities where id = pg_temp.id('p')), '1-6 공개 범위 밖 직원: 안 보임');
select pg_temp.act_as('demo-org1');                                            -- B기관 '소통' 관리자
select pg_temp.expect(not exists (select 1 from public.communities where id = pg_temp.id('p')),
                      '1-7 관리자 권한(소통)으로는 비공개 커뮤니티가 보이지 않음');
select pg_temp.act_as('demo-admin');
select pg_temp.expect(not exists (select 1 from public.communities where id = pg_temp.id('p')),
                      '1-8 시스템 관리자도 비공개 커뮤니티가 보이지 않음');


-- ===========================================================================
-- 2. 가입 신청 → 승인 / 거절, 내보내기
-- ===========================================================================
select pg_temp.act_as('demo-worker5');
select pg_temp.expect_blocked(format($q$insert into public.community_members (community_id, user_id, role, status)
                                       values (%s, auth.uid(), '회원', '승인')$q$, pg_temp.id('p')),
                              '2-1 비공개는 스스로 승인 상태로 가입 불가');
insert into public.community_members (community_id, user_id, role, status) values (pg_temp.id('p'), auth.uid(), '회원', '신청');
select pg_temp.expect_blocked(format($q$update public.community_members set status = '승인'
                                       where community_id = %s and user_id = auth.uid()$q$, pg_temp.id('p')),
                              '2-2 신청자가 스스로 승인 불가');
select pg_temp.expect_blocked(format($q$select * from public.community_member_list(%s)$q$, pg_temp.id('p')),
                              '2-3 운영자가 아니면 신청 목록을 볼 수 없음');
select pg_temp.act_as('demo-worker8');
insert into public.community_members (community_id, user_id, role, status) values (pg_temp.id('p'), auth.uid(), '회원', '신청');

select pg_temp.act_as('demo-worker6');
select pg_temp.expect((select count(*) = 2 and bool_and(masked_name ~ '^시\*+[0-9]{2}$')
                       from public.community_member_list(pg_temp.id('p')) where status = '신청'),
                      '2-4 운영자: 신청 목록 2건, 이름은 가림');
update public.community_members set status = '승인'
 where community_id = pg_temp.id('p') and user_id = pg_temp.uid('demo-worker5');
delete from public.community_members
 where community_id = pg_temp.id('p') and user_id = pg_temp.uid('demo-worker8');                -- 거절 = 신청 행 삭제
select pg_temp.act_as('demo-worker5');
select pg_temp.expect(exists (select 1 from public.community_posts where community_id = pg_temp.id('p')),
                      '2-5 승인된 회원은 글이 보임');
insert into public.community_posts (community_id, title, body) values (pg_temp.id('p'), '회원 글', 'x');
select pg_temp.act_as('demo-worker8');
select pg_temp.expect(not exists (select 1 from public.community_members where community_id = pg_temp.id('p')),
                      '2-6 거절된 신청은 행이 지워짐');
select pg_temp.act_as('demo-worker6');
delete from public.community_members
 where community_id = pg_temp.id('p') and user_id = pg_temp.uid('demo-worker5');                -- 내보내기
select pg_temp.act_as('demo-worker5');
select pg_temp.expect(not exists (select 1 from public.community_posts where community_id = pg_temp.id('p')),
                      '2-7 내보낸 회원은 다시 글이 보이지 않음');


-- ===========================================================================
-- 3. 운영자 관리: 수정·삭제
-- ===========================================================================
select pg_temp.expect_blocked(format($q$update public.communities set name = '빼앗기' where id = %s$q$, pg_temp.id('p')),
                              '3-1 운영자가 아니면 수정 불가');
select pg_temp.expect_blocked(format($q$delete from public.communities where id = %s$q$, pg_temp.id('p')),
                              '3-2 운영자가 아니면 삭제 불가');
select pg_temp.act_as('demo-admin');
select pg_temp.expect_blocked(format($q$delete from public.communities where id = %s$q$, pg_temp.id('p')),
                              '3-3 시스템 관리자도 보이지 않는 비공개 커뮤니티는 삭제 불가');
select pg_temp.act_as('demo-worker6');
update public.communities set name = '시험 비공개 노조(수정)', description = '수정', is_private = true where id = pg_temp.id('p');
select pg_temp.expect((select name = '시험 비공개 노조(수정)' from public.communities where id = pg_temp.id('p')), '3-4 운영자 수정');
delete from public.communities where id = pg_temp.id('p');
select pg_temp.act_as_owner();
select pg_temp.expect(not exists (select 1 from public.communities where id = pg_temp.id('p'))
                      and not exists (select 1 from public.community_posts where community_id = pg_temp.id('p'))
                      and not exists (select 1 from public.community_members where community_id = pg_temp.id('p')),
                      '3-5 운영자 삭제: 글·회원도 함께 삭제');

-- 시스템 관리자: 공개 커뮤니티 삭제 가능
select pg_temp.act_as('demo-worker6');
insert into public.communities (name, is_private) values ('시험 공개 모임', false);
insert into t_ids select 'o', id from public.communities where name = '시험 공개 모임';
select pg_temp.act_as('demo-admin');
delete from public.communities where id = pg_temp.id('o');
select pg_temp.act_as_owner();
select pg_temp.expect(not exists (select 1 from public.communities where id = pg_temp.id('o')), '3-6 시스템 관리자: 공개 커뮤니티 삭제');


-- ===========================================================================
-- 4. 로그기록: 행위와 커뮤니티 번호만
-- ===========================================================================
select pg_temp.expect((select string_agg(action, ',' order by id) from public.audit_log
                       where id > (select id from t_audit0) and target_type = 'communities')
                      = '커뮤니티 가입 승인,커뮤니티 가입 거절,커뮤니티 회원 내보내기,커뮤니티 삭제,커뮤니티 삭제',
                      '4-1 승인·거절·내보내기·삭제가 로그기록에 남음 (삭제에 딸린 회원 행은 따로 남지 않음)');
select pg_temp.expect(not exists (select 1 from public.audit_log where id > (select id from t_audit0)
                                  and target_type = 'communities' and detail <> '{}'::jsonb),
                      '4-2 회원이 누구인지·내용 값은 남기지 않음');
select pg_temp.expect(app.mask_name('홍길동') = '홍*동' and app.mask_name('홍길') = '홍*'
                      and app.mask_name('시연근로자06') = '시****06', '4-3 이름 가리기 규칙 (화면과 같음)');

do $$ begin raise notice '=== 모든 검사 통과. 아래 rollback 으로 테스트 중 변경은 모두 되돌립니다 ==='; end $$;
select 'test_community_admin: 모든 검사 통과 (rollback 으로 변경 없음)' as expect;

rollback;
