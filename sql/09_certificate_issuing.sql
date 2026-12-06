-- =============================================================================
-- 한마음ON  09_certificate_issuing.sql  —  증명서 명의·발급기관·발급번호·수령 방법 (설계서 5.2.8, 6장)
-- 실행 순서: 01 → … → 08_certificate_files → 09_certificate_issuing  (01~08 을 적용했으면 이 파일만)
-- 여러 번 실행해도 결과가 같다. DROP TABLE·DELETE·TRUNCATE 는 쓰지 않는다. 기존 발급 건은 바꾸지 않는다.
--
--  * 조직: 본부(0) → 1차 소속기관(1) → 2차 소속기관(2) → 3차 소속기관·사무소(3). path 는 단계 제한이 없고
--    권한(has_scope subtree)은 'HQ.B' 로 시작하는 모든 하위 경로를 포함한다. level 제약만 0~3 으로 넓힌다.
--  * 명의(기관장명): 본부와 1차 기관만 organizations.signer_name 을 가진다. 2차·3차는 위의 1차 기관 명의,
--    본부 직속은 본부 명의. 발급 시점의 명의를 certificate_requests.signer_name 에 고정한다.
--  * 발급기관: [발급]을 누른 관리자의 소속 기관(officials.org_id). issue_org_id 를 DB 가 기록한다(직접 입력 불가).
--  * 발급번호: {발급기관 코드}-{연도}-{일련번호 4자리}. 기관·연도별 카운터 행을 잠그고 1씩 올려
--    빈틈없이·겹치지 않게 매긴다(발급이 취소·실패하면 카운터도 함께 되돌아간다). 재발급은 -R1, -R2 …
--  * 수령 방법: 'PDF 내려받기'(PDF 가 있어야 발급) / '방문 수령(원본)'(PDF 없이 발급, 담당자가 [수령 완료]).
--  * 기존 'HM-연도-…' 번호 건은 그대로 둔다 (화면에 "(구 번호 체계)" 표시).
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. 조직: 3차(사무소)까지, 기관 코드·명의
-- -----------------------------------------------------------------------------
do $$
declare v_name text;
begin
  select conname into v_name from pg_constraint
  where conrelid = 'public.organizations'::regclass and contype = 'c'
    and pg_get_constraintdef(oid) like '%level%' and pg_get_constraintdef(oid) not like '%parent_id%'
    and pg_get_constraintdef(oid) not like '%3%';
  if v_name is not null then
    execute format('alter table public.organizations drop constraint %I', v_name);
  end if;
  if not exists (select 1 from pg_constraint where conname = 'organizations_level_chk') then
    alter table public.organizations add constraint organizations_level_chk check (level between 0 and 3);
  end if;
end $$;

alter table public.organizations add column if not exists code        text;   -- 발급번호 앞부분 (예: B1)
alter table public.organizations add column if not exists signer_name text;   -- 증명서 명의 (본부·1차 기관만)

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'organizations_code_chk') then
    alter table public.organizations add constraint organizations_code_chk check (code is null or code ~ '^[A-Z0-9]{1,8}$');
  end if;
  if not exists (select 1 from pg_constraint where conname = 'organizations_code_key') then
    alter table public.organizations add constraint organizations_code_key unique (code);
  end if;
  if not exists (select 1 from pg_constraint where conname = 'organizations_signer_chk') then
    -- 명의는 본부(0)·1차 기관(1)만. 2차·3차는 위 1차 기관 명의를 쓴다
    alter table public.organizations add constraint organizations_signer_chk
      check (signer_name is null or level <= 1);
  end if;
end $$;

-- 시연용 3차 소속기관 (B-1기관 아래 사무소). 날씨·대기 조회 위치는 상위 기관과 같게
insert into public.organizations (name, level, parent_id, path, has_safety_committee, weather_nx, weather_ny, air_station)
select 'B-1 가상사무소', 3, p.id, 'HQ.B.B1.O1', false, p.weather_nx, p.weather_ny, p.air_station
from public.organizations p where p.path = 'HQ.B.B1'
on conflict (path) do nothing;

-- 기관 코드 (비어 있는 기관만): 본부 HQ, 1·2차는 경로 마지막 칸(A, B1 …), 3차는 2차 코드 + 마지막 칸(B1O1)
update public.organizations o
   set code = case
                when o.level = 0 then 'HQ'
                when o.level <= 2 then upper(split_part(o.path, '.', o.level + 1))
                else upper(split_part(o.path, '.', 3) || split_part(o.path, '.', 4))
              end
 where o.code is null and o.path ~ '^HQ(\.[A-Za-z0-9]+){0,3}$';

-- 명의 (비어 있는 본부·1차 기관만, 시연 값)
update public.organizations set signer_name = '본부장(가상)' where level = 0 and signer_name is null;
update public.organizations set signer_name = name || '장(가상)' where level = 1 and signer_name is null;

-- 경로 → 명의를 가진 기관 경로 (본부면 본부, 그 밖은 1차 기관)
create or replace function app.signer_path(p_path text)
returns text language sql immutable as $$
  select case when p_path is null then null
              when p_path = 'HQ' then 'HQ'
              else 'HQ.' || split_part(p_path, '.', 2) end
$$;

-- 기관 id → 그 기관 증명서 명의
create or replace function app.signer_name_for(p_org_id bigint)
returns text language sql stable security definer set search_path = public as $$
  select s.signer_name
  from public.organizations o join public.organizations s on s.path = app.signer_path(o.path)
  where o.id = p_org_id
$$;


-- -----------------------------------------------------------------------------
-- 2. certificate_requests: 수령 방법·명의·발급기관·수령·첫 내려받기
-- -----------------------------------------------------------------------------
alter table public.certificate_requests add column if not exists receive_method text not null default 'PDF 내려받기';
alter table public.certificate_requests add column if not exists signer_name         text;       -- 발급 시점 명의 (고정)
alter table public.certificate_requests add column if not exists issue_org_id        bigint references public.organizations (id);
alter table public.certificate_requests add column if not exists received_at         timestamptz; -- 방문 수령 완료
alter table public.certificate_requests add column if not exists received_by         uuid references auth.users (id) on delete set null;
alter table public.certificate_requests add column if not exists first_downloaded_at timestamptz; -- 본인 첫 PDF 내려받기 (홈 알림용)

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'certificate_requests_receive_chk') then
    alter table public.certificate_requests add constraint certificate_requests_receive_chk
      check (receive_method in ('PDF 내려받기', '방문 수령(원본)'));
  end if;
  if not exists (select 1 from pg_constraint where conname = 'certificate_requests_received_chk') then
    alter table public.certificate_requests add constraint certificate_requests_received_chk
      check (received_at is null or (receive_method = '방문 수령(원본)' and status = '발급'));
  end if;
end $$;
create index if not exists certificate_requests_issue_org_idx on public.certificate_requests (issue_org_id, issued_at);


-- -----------------------------------------------------------------------------
-- 3. 발급번호 카운터 (기관·연도별, 행 잠금). 앱에서 직접 읽거나 쓰지 않는다
-- -----------------------------------------------------------------------------
create table if not exists public.certificate_issue_counters (
    org_id   bigint   not null references public.organizations (id),
    year     integer  not null check (year between 2000 and 2100),
    last_no  integer  not null default 0 check (last_no between 0 and 9999),
    primary key (org_id, year)
);
alter table public.certificate_issue_counters enable row level security;      -- 정책 없음: 로그인 사용자는 볼 수 없음
revoke all on public.certificate_issue_counters from anon, authenticated;

-- 다음 발급번호. insert … on conflict do update 가 그 (기관, 연도) 행을 잠그므로 동시에 발급해도 겹치지 않는다
create or replace function app.next_issue_no(p_org_id bigint, p_year integer)
returns text language plpgsql security definer set search_path = public as $$
declare
  v_code text;
  v_no   integer;
begin
  select code into v_code from public.organizations where id = p_org_id;
  if v_code is null then
    raise exception '발급기관 코드가 없습니다. 시스템 관리자에게 기관 코드 등록을 요청하세요';
  end if;
  insert into public.certificate_issue_counters as c (org_id, year, last_no) values (p_org_id, p_year, 1)
  on conflict (org_id, year) do update set last_no = c.last_no + 1
  returning last_no into v_no;
  return v_code || '-' || p_year || '-' || lpad(v_no::text, 4, '0');
end $$;
revoke all on function app.next_issue_no(bigint, integer) from public, anon;
grant execute on function app.next_issue_no(bigint, integer) to authenticated;


-- -----------------------------------------------------------------------------
-- 4. 증명서 상태·발급 보호 (03 의 함수를 바꿈: 발급기관·명의·새 발급번호, 새 열 보호)
-- -----------------------------------------------------------------------------
create or replace function app.guard_certificate_request()
returns trigger language plpgsql as $$
declare
  v_owner boolean;
  v_org   bigint;
begin
  if tg_op = 'INSERT' then
    if app.is_end_user() then
      new.status := '신청';
      new.issue_no := null; new.issued_by := null; new.issued_at := null; new.decision_reason := null;
      new.signer_name := null; new.issue_org_id := null; new.received_at := null; new.received_by := null;
      new.first_downloaded_at := null;
    end if;
    return new;
  end if;
  if not app.is_end_user() then
    return new;
  end if;
  if (new.employee_id, new.cert_type, new.purpose, new.submit_to, new.copies, new.created_at, new.receive_method)
     is distinct from (old.employee_id, old.cert_type, old.purpose, old.submit_to, old.copies, old.created_at,
                       old.receive_method) then
    raise exception '증명서 신청 내용은 바꿀 수 없습니다. 취소 후 다시 신청하세요';
  end if;
  if (new.signer_name, new.issue_org_id, new.received_at, new.received_by, new.first_downloaded_at)
     is distinct from (old.signer_name, old.issue_org_id, old.received_at, old.received_by, old.first_downloaded_at)
     and not (old.status = '신청' and new.status = '발급') then
    raise exception '발급기관·명의·수령 기록은 직접 바꿀 수 없습니다';
  end if;
  if new.status is not distinct from old.status then
    if (new.issue_no, new.issued_by, new.issued_at, new.decision_reason)
       is distinct from (old.issue_no, old.issued_by, old.issued_at, old.decision_reason) then
      raise exception '발급 정보는 직접 바꿀 수 없습니다';
    end if;
    return new;
  end if;

  v_owner := app.my_employee_id() is not null and old.employee_id = app.my_employee_id();
  if v_owner and old.status = '신청' and new.status = '취소' then
    new.issue_no := null; new.issued_by := null; new.issued_at := null;
    new.decision_reason := old.decision_reason;
    return new;
  end if;
  if v_owner or app.my_official_id() is null then
    raise exception '허용되지 않는 상태 변경입니다 (% → %)', old.status, new.status;
  end if;
  new.decision_reason := nullif(trim(new.decision_reason), '');
  if old.status = '신청' and new.status = '발급' then
    select org_id into v_org from public.officials where id = app.my_official_id();
    new.issue_org_id := v_org;                                         -- 발급기관 = 발급한 관리자의 소속 기관
    new.signer_name := app.signer_name_for(v_org);                     -- 발급 시점 명의 고정
    if new.signer_name is null then
      raise exception '발급기관의 증명서 명의(기관장명)가 등록되지 않았습니다';
    end if;
    new.issue_no := app.next_issue_no(v_org, extract(year from app.today_kst())::int);
    new.issued_by := app.app_user_id();
    new.issued_at := now();
    new.received_at := null; new.received_by := null; new.first_downloaded_at := null;
  elsif old.status = '신청' and new.status = '반려' then
    if new.decision_reason is null then
      raise exception '반려 사유를 입력하세요';
    end if;
    new.issue_no := null;
    new.issued_by := app.app_user_id();
    new.issued_at := now();
    new.signer_name := null; new.issue_org_id := null;
  else
    raise exception '허용되지 않는 상태 변경입니다 (% → %)', old.status, new.status;
  end if;
  return new;
end $$;


-- -----------------------------------------------------------------------------
-- 5. PDF 가 있어야 발급: 'PDF 내려받기' 신청에만 (08 의 함수를 바꿈)
-- -----------------------------------------------------------------------------
create or replace function app.guard_certificate_file()
returns trigger language plpgsql as $$
begin
  if app.is_end_user()
     and (new.file_path, new.file_sha256, new.file_uploaded_at, new.file_uploaded_by)
         is distinct from (old.file_path, old.file_sha256, old.file_uploaded_at, old.file_uploaded_by) then
    raise exception '증명서 파일은 [파일 올리기]·[재발급]으로만 바꿀 수 있습니다';
  end if;
  if old.status = '신청' and new.status = '발급' and new.file_path is null
     and new.receive_method = 'PDF 내려받기' then
    raise exception '직인을 찍은 증명서 PDF 를 올려야 발급할 수 있습니다 (수령 방법: PDF 내려받기)';
  end if;
  return new;
end $$;


-- -----------------------------------------------------------------------------
-- 6. 방문 수령 완료 (담당자, 한 번만, 되돌리기 없음)
-- -----------------------------------------------------------------------------
create or replace function public.mark_certificate_received(p_request_id bigint)
returns void
language plpgsql security definer set search_path = public as $$
declare r record;
begin
  if app.app_user_id() is null then
    raise exception '로그인한 사용자만 처리할 수 있습니다';
  end if;
  select id, employee_id, status, receive_method, received_at into r
  from public.certificate_requests where id = p_request_id for update;
  if not found or not app.has_scope('인사복무', app.employee_org_path(r.employee_id)) then
    raise exception '처리할 수 없는 신청입니다 (관할 밖이거나 권한 없음)';
  end if;
  if r.status <> '발급' or r.receive_method <> '방문 수령(원본)' then
    raise exception '발급된 방문 수령 증명서만 수령 완료로 바꿀 수 있습니다';
  end if;
  if r.received_at is not null then
    raise exception '이미 수령 완료된 증명서입니다';
  end if;
  update public.certificate_requests set received_at = now(), received_by = app.app_user_id() where id = r.id;
  perform public.write_audit_log('증명서 수령 완료', 'certificate_requests', p_request_id::text, '{}'::jsonb);
end $$;
revoke all on function public.mark_certificate_received(bigint) from public, anon;
grant execute on function public.mark_certificate_received(bigint) to authenticated;


-- -----------------------------------------------------------------------------
-- 7. 본인 첫 PDF 내려받기 기록 (홈 "새로 발급된 증명서" 알림용, 본인만, 처음 한 번)
-- -----------------------------------------------------------------------------
create or replace function public.mark_certificate_downloaded(p_request_id bigint)
returns void
language plpgsql security definer set search_path = public as $$
begin
  if app.my_employee_id() is null then
    return;                                            -- 관리자가 확인용으로 내려받은 것은 기록하지 않는다
  end if;
  update public.certificate_requests set first_downloaded_at = now()
   where id = p_request_id and employee_id = app.my_employee_id()
     and status = '발급' and file_path is not null and first_downloaded_at is null;
end $$;
revoke all on function public.mark_certificate_downloaded(bigint) from public, anon;
grant execute on function public.mark_certificate_downloaded(bigint) to authenticated;
