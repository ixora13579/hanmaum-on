-- =============================================================================
-- 한마음ON  08_certificate_files.sql  —  증명서 직인 스캔 PDF (설계서 5.2.8, 6장, 7장)
-- 실행 순서: 01 → … → 07_step_rules → 08_certificate_files  (이미 01~07 을 적용했으면 이 파일만)
-- 여러 번 실행해도 결과가 같다. DROP TABLE·DELETE·TRUNCATE 는 쓰지 않는다.
--
-- 흐름
--  1. 직원 신청 (지금과 같음)
--  2. 담당자(관할 '인사복무' 관리자)가 초안 HTML 을 내려받아 인쇄·직인 날인 → 스캔 PDF 를 올린다
--     (Storage 비공개 버킷 certificates, 경로 {신청 번호}/{무작위 uuid}.pdf, 원래 파일 이름은 저장하지 않음)
--  3. attach_certificate_file 로 신청에 파일을 연결한다. 발급 전에는 다시 올려 바꿀 수 있다.
--  4. 발급은 파일이 연결돼 있을 때만 된다 (트리거). 발급번호는 기존 트리거가 매긴다.
--  5. 발급 뒤 교체는 reissue_certificate 로만: 이전 파일은 certificate_file_history 에 남기고 새 발급번호.
--     (08 이전 방식으로 파일 없이 발급된 건도 재발급으로 PDF 를 붙일 수 있다. 남길 이전 파일은 없다)
--
-- 보안
--  * 버킷은 비공개(public = false), 5MB, application/pdf 만. 내려받기는 앱이 60초 signed URL 로만 한다.
--  * storage.objects 정책: 올리기 = 해당 신청 직원의 관할 '인사복무' 관리자, 신청 상태 '신청'(첫 발급) 또는
--    '발급'(재발급 파일)일 때만. 내려받기(signed URL 생성 포함) = 신청 직원 본인 또는 같은 범위 관리자.
--    시스템 관리자 예외 없음. 수정·삭제 정책 없음. anon 정책 없음.
--  * 파일 열(file_*)은 아래 두 함수로만 바뀐다. 로그인 사용자의 직접 수정은 트리거가 거부한다.
--  * 로그기록에는 신청 번호와 행위만 남긴다 (파일 내용·이름·경로 없음).
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. certificate_requests 에 파일 열 추가
-- -----------------------------------------------------------------------------
alter table public.certificate_requests add column if not exists file_path        text;          -- {신청 번호}/{uuid}.pdf
alter table public.certificate_requests add column if not exists file_uploaded_at timestamptz;
alter table public.certificate_requests add column if not exists file_uploaded_by uuid references auth.users (id) on delete set null;
alter table public.certificate_requests add column if not exists file_sha256      text;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'certificate_requests_file_chk') then
    alter table public.certificate_requests add constraint certificate_requests_file_chk check (
      (file_path is null and file_sha256 is null and file_uploaded_at is null)
      or (file_path ~ ('^' || id::text || '/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.pdf$')
          and file_sha256 ~ '^[0-9a-f]{64}$' and file_uploaded_at is not null));
  end if;
end $$;


-- -----------------------------------------------------------------------------
-- 2. 재발급 때 바뀐 이전 파일 이력 (추가만)
-- -----------------------------------------------------------------------------
create table if not exists public.certificate_file_history (
    id                bigint generated always as identity primary key,
    request_id        bigint      not null references public.certificate_requests (id),
    issue_no          text        not null,                 -- 그 파일의 발급번호
    file_path         text        not null,
    file_sha256       text        not null,
    file_uploaded_at  timestamptz not null,
    file_uploaded_by  uuid        references auth.users (id) on delete set null,
    issued_at         timestamptz,
    replaced_at       timestamptz not null default now(),
    replaced_by       uuid        references auth.users (id) on delete set null
);
create index if not exists certificate_file_history_req_idx on public.certificate_file_history (request_id, replaced_at);

create or replace function app.block_certificate_file_history_change()
returns trigger language plpgsql as $$
begin
  raise exception '증명서 파일 이력은 수정하거나 삭제할 수 없습니다';
end $$;

drop trigger if exists trg_block_change on public.certificate_file_history;
create trigger trg_block_change before update or delete on public.certificate_file_history
  for each row execute function app.block_certificate_file_history_change();
drop trigger if exists trg_block_truncate on public.certificate_file_history;
create trigger trg_block_truncate before truncate on public.certificate_file_history
  for each statement execute function app.block_certificate_file_history_change();

alter table public.certificate_file_history enable row level security;
revoke all on public.certificate_file_history from anon;
revoke insert, update, delete, truncate on public.certificate_file_history from authenticated;
grant select on public.certificate_file_history to authenticated;

drop policy if exists certificate_file_history_select on public.certificate_file_history;
create policy certificate_file_history_select on public.certificate_file_history for select to authenticated
  using (exists (select 1 from public.certificate_requests r where r.id = request_id));   -- 신청을 볼 수 있는 사람 (RLS 위임)


-- -----------------------------------------------------------------------------
-- 3. 권한 판단 도우미 (Storage 정책·함수에서 사용. security definer: 필요한 값만 돌려준다)
-- -----------------------------------------------------------------------------
-- Storage 경로 '{신청 번호}/{uuid}.pdf' → 신청 번호 (형식이 다르면 null)
create or replace function app.cert_request_id_of(p_name text)
returns bigint language sql immutable as $$
  select case
    when p_name ~ '^[0-9]{1,18}/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.pdf$'
    then split_part(p_name, '/', 1)::bigint
  end
$$;

-- 올리기: 그 신청 직원의 관할 '인사복무' 관리자 + 신청 상태 '신청'(첫 발급) 또는 '발급'(재발급)
create or replace function app.cert_file_upload_ok(p_request_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select p_request_id is not null and exists (
    select 1 from public.certificate_requests r
    where r.id = p_request_id and r.status in ('신청', '발급')
      and app.has_scope('인사복무', app.employee_org_path(r.employee_id)))
$$;

-- 내려받기: 신청 직원 본인 또는 같은 범위 관리자 (시스템 관리자 예외 없음)
create or replace function app.cert_file_read_ok(p_request_id bigint)
returns boolean language sql stable security definer set search_path = public as $$
  select p_request_id is not null and exists (
    select 1 from public.certificate_requests r
    where r.id = p_request_id
      and (r.employee_id = app.my_employee_id()
           or app.has_scope('인사복무', app.employee_org_path(r.employee_id))))
$$;


-- -----------------------------------------------------------------------------
-- 4. 비공개 버킷과 storage.objects 정책
-- -----------------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('certificates', 'certificates', false, 5242880, array['application/pdf'])
on conflict (id) do update
  set public = false, file_size_limit = 5242880, allowed_mime_types = array['application/pdf'];

drop policy if exists certificates_insert on storage.objects;
drop policy if exists certificates_select on storage.objects;
create policy certificates_insert on storage.objects for insert to authenticated
  with check (bucket_id = 'certificates'
              and app.cert_file_upload_ok(app.cert_request_id_of(name)));
create policy certificates_select on storage.objects for select to authenticated
  using (bucket_id = 'certificates'
         and app.cert_file_read_ok(app.cert_request_id_of(name)));
-- 수정(update)·삭제(delete) 정책은 만들지 않는다: 올린 파일은 덮어쓰거나 지울 수 없다.


-- -----------------------------------------------------------------------------
-- 5. 파일 열 보호 + 발급은 파일이 있을 때만
--    (03 의 trg_guard_certificate 다음에 실행되도록 이름을 trg_guard_certificate_file 로 둔다)
-- -----------------------------------------------------------------------------
create or replace function app.guard_certificate_file()
returns trigger language plpgsql as $$
begin
  if app.is_end_user()
     and (new.file_path, new.file_sha256, new.file_uploaded_at, new.file_uploaded_by)
         is distinct from (old.file_path, old.file_sha256, old.file_uploaded_at, old.file_uploaded_by) then
    raise exception '증명서 파일은 [파일 올리기]·[재발급]으로만 바꿀 수 있습니다';
  end if;
  if old.status = '신청' and new.status = '발급' and new.file_path is null then
    raise exception '직인을 찍은 증명서 PDF 를 올려야 발급할 수 있습니다';
  end if;
  return new;
end $$;

drop trigger if exists trg_guard_certificate_file on public.certificate_requests;
create trigger trg_guard_certificate_file before update on public.certificate_requests
  for each row execute function app.guard_certificate_file();


-- -----------------------------------------------------------------------------
-- 6. 파일 연결 함수 (발급 전, 다시 올리면 바뀜)
--    security definer: 파일 열은 이 함수로만 바뀐다. 권한은 함수 안에서 직접 확인한다.
-- -----------------------------------------------------------------------------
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
     set file_path = p_path, file_sha256 = p_sha256, file_uploaded_at = now(), file_uploaded_by = app.app_user_id()
   where id = p_request_id;
  perform public.write_audit_log('증명서 파일 올리기', 'certificate_requests', p_request_id::text, '{}'::jsonb);
end $$;

revoke all on function public.attach_certificate_file(bigint, text, text) from public, anon;
grant execute on function public.attach_certificate_file(bigint, text, text) to authenticated;


-- -----------------------------------------------------------------------------
-- 7. 재발급 (발급 뒤 파일 교체): 이전 파일을 이력에 남기고 새 파일·새 발급번호
--    새 발급번호 = 원래 발급번호 기준 + '-R{재발급 횟수}' (예: HM-2026-000123-R1)
--    파일 없이 발급된 예전 건은 이력 없이 새 파일·새 발급번호(-R1)만 정한다.
-- -----------------------------------------------------------------------------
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
  select id, employee_id, status, issue_no, issued_at, file_path, file_sha256, file_uploaded_at, file_uploaded_by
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
      (request_id, issue_no, file_path, file_sha256, file_uploaded_at, file_uploaded_by, issued_at, replaced_by)
    values (r.id, r.issue_no, r.file_path, r.file_sha256, r.file_uploaded_at, r.file_uploaded_by, r.issued_at,
            app.app_user_id());
  end if;
  v_base := regexp_replace(r.issue_no, '-R[0-9]+$', '');
  v_no := v_base || '-R' || v_n;

  update public.certificate_requests
     set file_path = p_path, file_sha256 = p_sha256, file_uploaded_at = now(), file_uploaded_by = app.app_user_id(),
         issue_no = v_no, issued_by = app.app_user_id(), issued_at = now()
   where id = r.id;
  perform public.write_audit_log('증명서 재발급', 'certificate_requests', p_request_id::text, '{}'::jsonb);
  return v_no;
end $$;

revoke all on function public.reissue_certificate(bigint, text, text) from public, anon;
grant execute on function public.reissue_certificate(bigint, text, text) to authenticated;
