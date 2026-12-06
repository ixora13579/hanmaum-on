-- =============================================================================
-- 한마음ON  sql/tests/test_certificate_files.sql  —  증명서 PDF 버킷·정책·발급·재발급 검증 (08 적용 후)
--
-- * 01~08 을 적용한 개발·시연 DB 에서 Supabase SQL Editor 로 실행한다.
-- * 전체가 begin … rollback 이라 신청·파일 기록·로그기록에 아무것도 남지 않는다.
--   (Storage 파일 자체는 만들지 않고 storage.objects 행만 흉내 낸다. rollback 으로 함께 사라진다)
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
create function pg_temp.path(p_k text, p_n int) returns text language sql stable as $$
  select pg_temp.id(p_k)::text || '/0000000' || p_n || '-0000-4000-8000-000000000000.pdf' $$;
create function pg_temp.put(p_k text, p_n int) returns void language sql as $$
  insert into storage.objects (bucket_id, name, owner_id) values ('certificates', pg_temp.path(p_k, p_n), auth.uid()::text) $$;
create temp table t_audit0 as select coalesce(max(id), 0) as id from public.audit_log;
grant select on t_audit0 to authenticated;

-- 시험용 신청 2건 (demo-worker6: B-1기관)
select pg_temp.act_as('demo-worker6');
insert into public.certificate_requests (employee_id, cert_type, purpose, copies)
values (app.my_employee_id(), '재직증명서', '시험', 1), (app.my_employee_id(), '경력증명서', '시험', 1);
insert into t_ids select 'c1', min(id) from public.certificate_requests where purpose = '시험' and employee_id = app.my_employee_id()
  and created_at = now();
insert into t_ids select 'c2', max(id) from public.certificate_requests where purpose = '시험' and employee_id = app.my_employee_id()
  and created_at = now();


-- ===========================================================================
-- 1. 버킷·정책 구조
-- ===========================================================================
select pg_temp.act_as_owner();
select pg_temp.expect((select not public and file_size_limit = 5242880 and allowed_mime_types = array['application/pdf']
                       from storage.buckets where id = 'certificates'), '1-1 버킷 비공개·5MB·PDF만');
select pg_temp.expect((select count(*) from pg_policies where schemaname = 'storage' and tablename = 'objects'
                       and policyname like 'certificates_%') = 2
                      and not exists (select 1 from pg_policies where schemaname = 'storage' and tablename = 'objects'
                                      and policyname like 'certificates_%' and cmd in ('UPDATE', 'DELETE', 'ALL')),
                      '1-2 정책은 올리기·내려받기 2개, 수정·삭제 없음');
select pg_temp.expect(not exists (select 1 from pg_policies where schemaname = 'storage' and tablename = 'objects'
                                  and policyname like 'certificates_%' and 'anon' = any (roles)),
                      '1-3 anon 정책 없음');
select pg_temp.expect((select relrowsecurity from pg_class where oid = 'public.certificate_file_history'::regclass),
                      '1-4 이력 테이블 RLS 켜짐');


-- ===========================================================================
-- 2. 올리기 권한
-- ===========================================================================
select pg_temp.act_as('demo-worker6');
select pg_temp.expect_blocked($q$select pg_temp.put('c1', 1)$q$, '2-1 신청 직원 본인은 올릴 수 없음');
select pg_temp.act_as('demo-hq');
select pg_temp.expect_blocked($q$select pg_temp.put('c1', 1)$q$, '2-2 관할 밖 관리자(demo-hq) 올릴 수 없음');
select pg_temp.act_as('demo-admin');
select pg_temp.expect_blocked($q$select pg_temp.put('c1', 1)$q$, '2-3 시스템 관리자도 올릴 수 없음');
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked($q$insert into storage.objects (bucket_id, name, owner_id)
                                 values ('certificates', pg_temp.id('c1') || '/a.pdf', auth.uid()::text)$q$,
                              '2-4 경로 형식이 다르면 거부');
select pg_temp.put('c1', 1);
select pg_temp.expect(exists (select 1 from storage.objects where name = pg_temp.path('c1', 1)), '2-5 관할 관리자 올리기');


-- ===========================================================================
-- 3. 발급은 파일이 있을 때만, 파일 열은 함수로만
-- ===========================================================================
select pg_temp.expect_blocked(format($q$update public.certificate_requests set status = '발급' where id = %s$q$, pg_temp.id('c1')),
                              '3-1 파일 없이 발급 거부');
select pg_temp.expect_blocked(format($q$update public.certificate_requests
                                       set file_path = %L, file_sha256 = repeat('a', 64), file_uploaded_at = now()
                                       where id = %s$q$, pg_temp.path('c1', 1), pg_temp.id('c1')),
                              '3-2 파일 열 직접 수정 거부');
select pg_temp.expect_blocked(format($q$select public.attach_certificate_file(%s, %L, repeat('a', 64))$q$,
                                     pg_temp.id('c1'), pg_temp.path('c1', 9)), '3-3 올리지 않은 파일 연결 거부');
select pg_temp.expect_blocked(format($q$select public.attach_certificate_file(%s, %L, repeat('a', 64))$q$,
                                     pg_temp.id('c2'), pg_temp.path('c1', 1)), '3-4 다른 신청의 파일 연결 거부');
select public.attach_certificate_file(pg_temp.id('c1'), pg_temp.path('c1', 1), repeat('a', 64));
select pg_temp.put('c1', 2);                                                     -- 발급 전 다시 올리기
select public.attach_certificate_file(pg_temp.id('c1'), pg_temp.path('c1', 2), repeat('b', 64));
select pg_temp.expect((select file_path = pg_temp.path('c1', 2) and file_sha256 = repeat('b', 64)
                              and file_uploaded_by = app.app_user_id()
                       from public.certificate_requests where id = pg_temp.id('c1')), '3-5 발급 전 다시 올리면 바뀜');
update public.certificate_requests set status = '발급' where id = pg_temp.id('c1');
select pg_temp.expect((select status = '발급' and issue_no ~ '^[A-Z0-9]+-[0-9]{4}-[0-9]+$' from public.certificate_requests where id = pg_temp.id('c1')),
                      '3-6 파일이 있으면 발급, 발급번호 부여');
select pg_temp.put('c1', 3);
select pg_temp.expect_blocked(format($q$select public.attach_certificate_file(%s, %L, repeat('c', 64))$q$,
                                     pg_temp.id('c1'), pg_temp.path('c1', 3)), '3-7 발급 뒤에는 연결 대신 재발급만');


-- ===========================================================================
-- 4. 재발급: 이전 파일 이력, 새 발급번호
-- ===========================================================================
select public.reissue_certificate(pg_temp.id('c1'), pg_temp.path('c1', 3), repeat('c', 64));
select pg_temp.expect((select issue_no ~ '^[A-Z0-9]+-[0-9]{4}-[0-9]+-R1$' and file_path = pg_temp.path('c1', 3)
                       from public.certificate_requests where id = pg_temp.id('c1')), '4-1 재발급: 새 파일·새 발급번호(-R1)');
select pg_temp.expect((select count(*) = 1 and bool_and(file_path = pg_temp.path('c1', 2) and issue_no !~ '-R')
                       from public.certificate_file_history where request_id = pg_temp.id('c1')),
                      '4-2 이전 파일은 이력으로 남음');
select pg_temp.put('c1', 4);
select public.reissue_certificate(pg_temp.id('c1'), pg_temp.path('c1', 4), repeat('d', 64));
select pg_temp.expect((select issue_no ~ '-R2$' from public.certificate_requests where id = pg_temp.id('c1')),
                      '4-3 두 번째 재발급 -R2');
-- 파일 없이 발급된 예전 건(08 이전): 재발급으로 PDF 를 붙이면 이력 없이 -R1
select pg_temp.act_as_owner();
insert into t_ids select 'old', id from public.certificate_requests c
  where c.status = '발급' and c.file_path is null
    and app.employee_org_path(c.employee_id) = 'HQ.B.B1' order by id limit 1;
select pg_temp.act_as('demo-org2');
do $$
begin
  if pg_temp.id('old') is null then
    raise notice 'PASS: 4-3b 파일 없이 발급된 예전 건 없음 (건너뜀)';
    return;
  end if;
  perform pg_temp.put('old', 1);
  perform public.reissue_certificate(pg_temp.id('old'), pg_temp.path('old', 1), repeat('e', 64));
  if not (select issue_no ~ '-R1$' and file_path is not null from public.certificate_requests where id = pg_temp.id('old'))
     or exists (select 1 from public.certificate_file_history where request_id = pg_temp.id('old')) then
    raise exception 'FAIL: 4-3b 파일 없는 예전 발급 건 재발급';
  end if;
  raise notice 'PASS: 4-3b 파일 없는 예전 발급 건 재발급 (이력 없음, -R1)';
end $$;
select pg_temp.expect_blocked(format('update public.certificate_file_history set file_path = %L where request_id = %s',
                                     'x', pg_temp.id('c1')), '4-4 이력 수정 불가');
select pg_temp.expect_blocked(format('delete from public.certificate_file_history where request_id = %s', pg_temp.id('c1')),
                              '4-5 이력 삭제 불가');


-- ===========================================================================
-- 5. 내려받기 범위, 수정·삭제 불가
-- ===========================================================================
select pg_temp.expect_blocked(format($q$update storage.objects set name = name where name = %L$q$, pg_temp.path('c1', 1)),
                              '5-1 관리자도 파일 수정 불가');
select pg_temp.expect_blocked(format($q$delete from storage.objects where name = %L$q$, pg_temp.path('c1', 1)),
                              '5-2 관리자도 파일 삭제 불가');
select pg_temp.act_as('demo-worker6');
select pg_temp.expect((select count(*) from storage.objects where bucket_id = 'certificates'
                       and app.cert_request_id_of(name) = pg_temp.id('c1')) = 4, '5-3 신청 직원 본인 내려받기 가능 (이전 파일 포함)');
select pg_temp.expect((select count(*) from public.certificate_file_history where request_id = pg_temp.id('c1')) = 2,
                      '5-4 본인은 재발급 이력 확인 가능');
select pg_temp.act_as('demo-worker5');
select pg_temp.expect(not exists (select 1 from storage.objects where bucket_id = 'certificates'
                                  and app.cert_request_id_of(name) = pg_temp.id('c1')), '5-5 다른 직원 내려받기 불가');
select pg_temp.act_as('demo-admin');
select pg_temp.expect(not exists (select 1 from storage.objects where bucket_id = 'certificates'
                                  and app.cert_request_id_of(name) = pg_temp.id('c1')), '5-6 시스템 관리자 내려받기 불가');
select pg_temp.act_as('demo-hq');
select pg_temp.expect(not exists (select 1 from storage.objects where bucket_id = 'certificates'
                                  and app.cert_request_id_of(name) = pg_temp.id('c1')), '5-7 관할 밖 관리자 내려받기 불가');
select pg_temp.act_as_owner();
set local role anon;
select pg_temp.expect_blocked($q$select 1 from storage.objects where bucket_id = 'certificates'$q$, '5-8 비로그인 불가');
reset role;

-- 취소된 신청에는 올릴 수 없음
select pg_temp.act_as('demo-worker6');
update public.certificate_requests set status = '취소' where id = pg_temp.id('c2');
select pg_temp.act_as('demo-org2');
select pg_temp.expect_blocked($q$select pg_temp.put('c2', 1)$q$, '5-9 취소된 신청에는 올릴 수 없음');


-- ===========================================================================
-- 6. 로그기록: 신청 번호와 행위만
-- ===========================================================================
select pg_temp.act_as_owner();
select pg_temp.expect((select count(*) from public.audit_log where id > (select id from t_audit0)
                       and action = '증명서 파일 올리기' and target_id = pg_temp.id('c1')::text) = 2, '6-1 파일 올리기 2건');
select pg_temp.expect((select count(*) from public.audit_log where id > (select id from t_audit0)
                       and action = '증명서 재발급' and target_id = pg_temp.id('c1')::text) = 2, '6-2 재발급 2건 (c1)');
select pg_temp.expect(not exists (select 1 from public.audit_log where id > (select id from t_audit0)
                                  and action in ('증명서 파일 올리기', '증명서 재발급') and detail <> '{}'::jsonb),
                      '6-3 파일 내용·이름·경로 없음');
select pg_temp.expect(not exists (select 1 from public.audit_log where id > (select id from t_audit0)
                                  and detail::text like '%.pdf%'), '6-4 어떤 로그에도 파일 경로 없음');

do $$ begin raise notice '=== 모든 검사 통과. 아래 rollback 으로 테스트 중 변경은 모두 되돌립니다 ==='; end $$;
select 'test_certificate_files: 모든 검사 통과 (rollback 으로 변경 없음)' as expect;

rollback;
