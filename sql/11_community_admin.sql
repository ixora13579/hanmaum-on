-- =============================================================================
-- 한마음ON  11_community_admin.sql  —  커뮤니티 비공개 가입 절차·운영자 관리·삭제 (설계서 5.6, 6.2, 6.3)
-- 실행 순서: 01 → … → 10_corrections → 11_community_admin  (01~10 을 적용했으면 이 파일만)
-- 여러 번 실행해도 결과가 같다. DROP TABLE·DELETE·TRUNCATE 는 쓰지 않는다. 기존 SQL 파일은 고치지 않는다.
--
--  * 비공개 커뮤니티도 공개 범위 안의 "직원"에게는 목록(행: 이름·설명·비공개 여부)이 보인다.
--    관리자 권한(소통·시스템)은 비공개 커뮤니티 조회 조건에 쓰지 않는다 (설계서 6.3 원칙 유지).
--  * 글(community_posts) 읽기 규칙은 바꾸지 않는다: 비공개는 승인 회원·운영자만 (app.can_read_community).
--  * 가입 신청(status '신청')·승인(update)·거절·내보내기(delete)는 02 의 기존 정책을 그대로 쓴다.
--  * 커뮤니티 삭제: 운영자 본인 또는 시스템 관리자(시스템 관리자는 볼 수 있는 공개 커뮤니티만).
--    글·회원·신고는 외래키 on delete cascade 로 함께 지워진다.
--  * 로그기록: 가입 승인·거절·내보내기·커뮤니티 삭제. 행위와 커뮤니티 번호만 남기고, 누가 가입했는지
--    (노조 등 민감한 회원 정보)와 이름·설명 같은 내용 값은 남기지 않는다.
--  * 운영자 화면의 가입 신청 목록: 운영자도 직원 계정이라 다른 직원 이름을 볼 수 없으므로(employees RLS),
--    운영자에게만 가린 이름(홍*동)을 돌려주는 함수를 둔다.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. 목록: 비공개 커뮤니티도 공개 범위 안의 직원에게 행이 보이게 (02 의 정책을 바꿈)
-- -----------------------------------------------------------------------------
drop policy if exists communities_select on public.communities;
create policy communities_select on public.communities for select to authenticated
  using (
    owner_id = app.app_user_id()
    or app.is_community_member(id)
    or (not is_private and (
          scope_org_id is null
          or app.path_in_scope(app.my_org_path(), app.org_path(scope_org_id), 'subtree')
          or app.has_scope('소통', app.org_path(scope_org_id))
          or app.is_system_admin()))
    -- 비공개: 공개 범위 안의 재직 직원에게만 목록이 보인다 (관리자 권한은 쓰지 않음)
    or (is_private and app.my_employee_id() is not null and (
          scope_org_id is null
          or app.path_in_scope(app.my_org_path(), app.org_path(scope_org_id), 'subtree')))
  );


-- -----------------------------------------------------------------------------
-- 2. 삭제: 운영자 본인 또는 시스템 관리자
-- -----------------------------------------------------------------------------
drop policy if exists communities_delete on public.communities;
create policy communities_delete on public.communities for delete to authenticated
  using (owner_id = app.app_user_id() or app.is_system_admin());


-- -----------------------------------------------------------------------------
-- 3. 로그기록 (행위와 커뮤니티 번호만. 회원이 누구인지·내용 값은 남기지 않는다)
-- -----------------------------------------------------------------------------
create or replace function app.audit_community_member()
returns trigger language plpgsql security definer set search_path = public as $$
declare v_action text;
begin
  if tg_op = 'UPDATE' then
    if old.status = '신청' and new.status = '승인' then
      v_action := '커뮤니티 가입 승인';
    end if;
  elsif tg_op = 'DELETE' then
    -- 커뮤니티 삭제에 딸려 지워지는 행(부모가 이미 없음)과 본인 탈퇴는 기록하지 않는다
    if exists (select 1 from public.communities c where c.id = old.community_id)
       and old.user_id is distinct from app.app_user_id() then
      v_action := case when old.status = '신청' then '커뮤니티 가입 거절' else '커뮤니티 회원 내보내기' end;
    end if;
  end if;
  if v_action is not null then
    insert into public.audit_log (actor_id, action, target_type, target_id, detail)
    values (app.app_user_id(), v_action, 'communities', old.community_id::text, '{}'::jsonb);
  end if;
  return null;
end $$;

drop trigger if exists trg_audit_member on public.community_members;
create trigger trg_audit_member after update or delete on public.community_members
  for each row execute function app.audit_community_member();

create or replace function app.audit_community_delete()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  insert into public.audit_log (actor_id, action, target_type, target_id, detail)
  values (app.app_user_id(), '커뮤니티 삭제', 'communities', old.id::text, '{}'::jsonb);
  return null;
end $$;

drop trigger if exists trg_audit_delete on public.communities;
create trigger trg_audit_delete after delete on public.communities
  for each row execute function app.audit_community_delete();


-- -----------------------------------------------------------------------------
-- 4. 운영자용 회원·가입 신청 목록 (운영자만, 이름은 가림, 계정 id 는 승인·거절에 쓰도록 돌려줌)
-- -----------------------------------------------------------------------------
-- 이름 가리기 (core/ui.mask_name 과 같은 규칙: 홍길동 → 홍*동, 홍길 → 홍*, 시연근로자06 → 시*****06)
create or replace function app.mask_name(p_name text)
returns text language sql immutable as $$
  select case
    when p_name is null or char_length(trim(p_name)) <= 1 then trim(p_name)
    when char_length(trim(p_name)) = 2 then left(trim(p_name), 1) || '*'
    when right(trim(p_name), 2) ~ '^[0-9]{2}$'
      then left(trim(p_name), 1) || repeat('*', char_length(trim(p_name)) - 3) || right(trim(p_name), 2)
    else left(trim(p_name), 1) || repeat('*', char_length(trim(p_name)) - 2) || right(trim(p_name), 1)
  end
$$;

create or replace function public.community_member_list(p_community_id bigint)
returns table (user_id uuid, masked_name text, role text, status text, joined_at timestamptz)
language plpgsql security definer set search_path = public as $$
begin
  if not app.is_community_owner(p_community_id) then
    raise exception '커뮤니티 운영자만 볼 수 있습니다';
  end if;
  return query
    select m.user_id, app.mask_name(e.name), m.role, m.status, m.joined_at
    from public.community_members m
    left join public.employees e on e.user_id = m.user_id
    where m.community_id = p_community_id
    order by m.status, m.joined_at;
end $$;
revoke all on function public.community_member_list(bigint) from public, anon;
grant execute on function public.community_member_list(bigint) to authenticated;
