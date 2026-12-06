-- =============================================================================
-- 한마음ON  sql/tests/test_certificate_issuing.sql  —  3차 기관·명의·발급기관·발급번호·수령 방법 검증 (09 적용 후)
--
-- * 01~09 를 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 기관·신청·카운터·로그기록에 아무것도 남지 않는다.
-- * 발급번호는 실행 전 카운터 값과의 차이로 검사해, 화면에서 이미 발급한 DB 에서도 돌아간다.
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
create temp table t_txt (k text primary key, v text);
grant select, insert, update on t_txt to authenticated;
create function pg_temp.txt(p_k text) returns text language sql stable as $$ select v from t_txt where k = p_k $$;
create function pg_temp.year() returns int language sql stable as $$ select extract(year from app.today_kst())::int $$;
create function pg_temp.next_of(p_code text) returns int language sql stable security definer as $$
  select coalesce((select c.last_no from public.certificate_issue_counters c join public.organizations o on o.id = c.org_id
                   where o.code = p_code and c.year = extract(year from app.today_kst())::int), 0) + 1 $$;
create function pg_temp.new_cert(p_method text) returns bigint language sql as $$
  insert into public.certificate_requests (employee_id, cert_type, purpose, copies, receive_method)
  values (app.my_employee_id(), '재직증명서', '시험09', 1, p_method) returning id $$;
create temp table t_audit0 as select coalesce(max(id), 0) as id from public.audit_log;
grant select on t_audit0 to authenticated;


-- ===========================================================================
-- 1. 조직: 3차 기관, 코드·명의, 권한이 3차까지
-- ===========================================================================
select pg_temp.act_as_owner();
select pg_temp.expect((select level = 3 and code = 'B1O1' and signer_name is null
                       from public.organizations where path = 'HQ.B.B1.O1'), '1-1 3차 기관 B-1 가상사무소 (HQ.B.B1.O1)');
select pg_temp.expect((select string_agg(code, ',' order by path) from public.organizations
                       where path in ('HQ', 'HQ.A', 'HQ.B', 'HQ.B.B1')) = 'HQ,A,B,B1', '1-2 기관 코드');
select pg_temp.expect(app.signer_name_for((select id from public.organizations where path = 'HQ.B.B1.O1')) = 'B기관장(가상)'
                      and app.signer_name_for((select id from public.organizations where path = 'HQ.B.B1')) = 'B기관장(가상)'
                      and app.signer_name_for((select id from public.organizations where path = 'HQ.A')) = 'A기관장(가상)'
                      and app.signer_name_for((select id from public.organizations where path = 'HQ')) = '본부장(가상)',
                      '1-3 명의: 2차·3차는 위 1차 기관, 본부는 본부');
select pg_temp.expect_blocked($q$update public.organizations set signer_name = 'x' where path = 'HQ.B.B1'$q$,
                              '1-4 2차 기관에는 명의를 둘 수 없음');
insert into public.employees (employee_no, name, org_id, job_type, hire_date)
select 'T09-O1', '시험사무소직원', id, '행정실무원', '2024-01-02' from public.organizations where path = 'HQ.B.B1.O1';
insert into t_ids select 'o1emp', id from public.employees where employee_no = 'T09-O1';
select pg_temp.act_as('demo-org1');
select pg_temp.expect(app.has_scope('인사복무', 'HQ.B.B1.O1')
                      and exists (select 1 from public.employees where id = pg_temp.id('o1emp')),
                      '1-5 B기관 subtree 권한이 3차(사무소)까지');
select pg_temp.act_as('demo-org2');
select pg_temp.expect(not app.has_scope('인사복무', 'HQ.B.B1.O1')
                      and not exists (select 1 from public.employees where id = pg_temp.id('o1emp')),
                      '1-6 B-1 self 권한은 3차 미포함');
select pg_temp.act_as('demo-hq');
select pg_temp.expect(not app.has_scope('인사복무', 'HQ.B.B1.O1'), '1-7 본부 self 권한은 3차 미포함');


-- ===========================================================================
-- 2. 발급기관·명의·발급번호
-- ===========================================================================
select pg_temp.act_as('demo-worker6');
insert into t_ids values ('p1', pg_temp.new_cert('PDF 내려받기')), ('v1', pg_temp.new_cert('방문 수령(원본)')),
                         ('v2', pg_temp.new_cert('방문 수령(원본)')), ('v3', pg_temp.new_cert('방문 수령(원본)'));
with x as (
  insert into public.certificate_requests (employee_id, cert_type, purpose, copies, receive_method, signer_name,
                                           issue_org_id, received_at)
  values (app.my_employee_id(), '재직증명서', '시험09', 1, '방문 수령(원본)', '가짜 명의', 1, now()) returning id)
insert into t_ids select 'fake', id from x;
select pg_temp.expect((select issue_org_id is null and signer_name is null and received_at is null
                       from public.certificate_requests where id = pg_temp.id('fake')),
                      '2-0 신청 때 발급기관·명의 직접 지정 무시');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set receive_method = 'PDF 내려받기' where id = %s$q$,
                                     pg_temp.id('v1')), '2-1 수령 방법은 신청 뒤 바꿀 수 없음');

select pg_temp.act_as_owner();
insert into t_txt values ('b1_next', pg_temp.next_of('B1')::text), ('b_next', pg_temp.next_of('B')::text);
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set status = '발급' where id = %s$q$, pg_temp.id('p1')),
                              '2-2 PDF 내려받기 신청은 PDF 없이 발급 불가');
update public.certificate_requests set status = '발급' where id = pg_temp.id('v1');
update public.certificate_requests set status = '발급' where id = pg_temp.id('v2');
select pg_temp.expect((select issue_no = 'B1-' || pg_temp.year() || '-' || lpad(pg_temp.txt('b1_next'), 4, '0')
                              and issue_org_id = (select id from public.organizations where path = 'HQ.B.B1')
                              and signer_name = 'B기관장(가상)'
                       from public.certificate_requests where id = pg_temp.id('v1')),
                      '2-3 방문 수령은 PDF 없이 발급, 발급기관 B-1, 명의 B기관장, 번호 B1-연도-일련번호');
select pg_temp.expect((select issue_no = 'B1-' || pg_temp.year() || '-' || lpad((pg_temp.txt('b1_next')::int + 1)::text, 4, '0')
                       from public.certificate_requests where id = pg_temp.id('v2')), '2-4 같은 기관·연도는 다음 번호 (빈틈 없음)');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set issue_org_id = 1 where id = %s$q$, pg_temp.id('v1')),
                              '2-5 발급기관 직접 변경 불가');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set signer_name = 'x' where id = %s$q$, pg_temp.id('v1')),
                              '2-6 명의 직접 변경 불가');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set status = '반려', decision_reason = 'x',
                                       signer_name = 'x' where id = %s$q$, pg_temp.id('v3')), '2-6b 반려하며 명의 넣기 불가');

-- 다른 관리자(B기관 소속 demo-org1)가 발급하면 발급기관 B, 번호 B-연도-…
select pg_temp.act_as('demo-org1');
update public.certificate_requests set status = '발급' where id = pg_temp.id('v3');
select pg_temp.expect((select issue_no = 'B-' || pg_temp.year() || '-' || lpad(pg_temp.txt('b_next'), 4, '0')
                              and issue_org_id = (select id from public.organizations where path = 'HQ.B')
                       from public.certificate_requests where id = pg_temp.id('v3')),
                      '2-7 발급기관 = 발급한 관리자 소속 기관 (기관별 번호)');

-- 명의가 나중에 바뀌어도 발급된 증명서 명의는 그대로
select pg_temp.act_as_owner();
update public.organizations set signer_name = 'B기관장(바뀜)' where path = 'HQ.B';
select pg_temp.expect((select signer_name = 'B기관장(가상)' from public.certificate_requests where id = pg_temp.id('v1')),
                      '2-8 발급 뒤 기관장명이 바뀌어도 발급 명의 유지');
select pg_temp.expect(exists (select 1 from public.certificate_requests where issue_no ~ '^HM-' and status = '발급')
                      or not exists (select 1 from public.certificate_requests where issued_at < now() - interval '1 second'),
                      '2-9 기존 HM- 번호 발급 건은 그대로');


-- ===========================================================================
-- 3. 방문 수령 완료, 재발급(번호 -R1, 발급기관·명의 유지)
-- ===========================================================================
select pg_temp.act_as('demo-worker6');
select pg_temp.expect_blocked(format('select public.mark_certificate_received(%s)', pg_temp.id('v1')), '3-1 직원은 수령 완료 처리 불가');
select pg_temp.act_as('demo-org2');
select public.mark_certificate_received(pg_temp.id('v1'));
select pg_temp.expect((select received_at is not null and received_by = app.app_user_id()
                       from public.certificate_requests where id = pg_temp.id('v1')), '3-2 수령 완료 기록');
select pg_temp.expect_blocked(format('select public.mark_certificate_received(%s)', pg_temp.id('v1')), '3-3 수령 완료는 한 번만');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set received_at = null where id = %s$q$, pg_temp.id('v1')),
                              '3-4 수령 완료 되돌리기 불가');
-- 방문 수령 건에 PDF 붙이기(재발급)
insert into storage.objects (bucket_id, name, owner_id)
values ('certificates', pg_temp.id('v2') || '/00000009-0000-4000-8000-000000000000.pdf', auth.uid()::text);
select public.reissue_certificate(pg_temp.id('v2'), pg_temp.id('v2') || '/00000009-0000-4000-8000-000000000000.pdf', repeat('9', 64));
select pg_temp.expect((select issue_no = 'B1-' || pg_temp.year() || '-' || lpad((pg_temp.txt('b1_next')::int + 1)::text, 4, '0') || '-R1'
                              and signer_name = 'B기관장(가상)' and issue_org_id = (select id from public.organizations where path = 'HQ.B.B1')
                              and file_path is not null
                       from public.certificate_requests where id = pg_temp.id('v2')), '3-5 재발급: 원래 번호-R1, 발급기관·명의 유지');


-- ===========================================================================
-- 4. 첫 내려받기 기록, 카운터 비공개, 로그기록
-- ===========================================================================
select pg_temp.act_as('demo-worker6');
select public.mark_certificate_downloaded(pg_temp.id('v2'));
select pg_temp.expect((select first_downloaded_at is not null from public.certificate_requests where id = pg_temp.id('v2')),
                      '4-1 본인 첫 내려받기 기록');
select pg_temp.expect_blocked(format($q$update public.certificate_requests set first_downloaded_at = null where id = %s$q$,
                                     pg_temp.id('v2')), '4-2 첫 내려받기 기록 직접 변경 불가');
select pg_temp.expect_blocked('select 1 from public.certificate_issue_counters', '4-3 직원은 카운터를 볼 수 없음');
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked('select 1 from public.certificate_issue_counters', '4-4 관리자도 카운터를 볼 수 없음');
select pg_temp.expect_blocked('update public.certificate_issue_counters set last_no = 0', '4-5 카운터 직접 수정 불가');
select pg_temp.act_as_owner();
select pg_temp.expect((select relrowsecurity from pg_class where oid = 'public.certificate_issue_counters'::regclass),
                      '4-6 카운터 테이블 RLS 켜짐');
select pg_temp.expect((select count(*) from public.audit_log where id > (select id from t_audit0)
                       and action = '증명서 수령 완료' and target_id = pg_temp.id('v1')::text and detail = '{}'::jsonb) = 1,
                      '4-7 수령 완료 로그기록 (신청 번호와 행위만)');

do $$ begin raise notice '=== 모든 검사 통과. 아래 rollback 으로 테스트 중 변경은 모두 되돌립니다 ==='; end $$;
select 'test_certificate_issuing: 모든 검사 통과 (rollback 으로 변경 없음)' as expect;

rollback;
