-- =============================================================================
-- 한마음ON  12_community_member_org.sql  —  운영자 메뉴 가입자 현황에 소속 기관 추가 (설계서 5.6)
-- 실행 순서: 01 → … → 11_community_admin → 12_community_member_org  (01~11 을 적용했으면 이 파일만)
-- 여러 번 실행해도 결과가 같다. 테이블·데이터는 바꾸지 않는다(함수 하나만 다시 만든다). 기존 SQL 파일은 고치지 않는다.
--
--  * community_member_list 가 돌려주는 열에 소속 기관 이름(org_name)을 더한다.
--    돌려주는 열 구성이 바뀌면 PostgreSQL 은 create or replace 로 바꿀 수 없어서, 이 함수만 지우고 다시 만든다.
--  * 운영자 확인은 그대로 함수 맨 앞에서 한다. 운영자가 아니면 아무것도 돌려주지 않고 거부한다.
--  * 이름은 계속 가려서(app.mask_name) 돌려준다. 회원 수·명단은 운영자 화면에서만 쓴다.
-- =============================================================================

drop function if exists public.community_member_list(bigint);

create function public.community_member_list(p_community_id bigint)
returns table (user_id uuid, masked_name text, org_name text, role text, status text, joined_at timestamptz)
language plpgsql security definer set search_path = public as $$
begin
  if not app.is_community_owner(p_community_id) then
    raise exception '커뮤니티 운영자만 볼 수 있습니다';
  end if;
  return query
    select m.user_id, app.mask_name(e.name), o.name, m.role, m.status, m.joined_at
    from public.community_members m
    left join public.employees e on e.user_id = m.user_id
    left join public.organizations o on o.id = e.org_id
    where m.community_id = p_community_id
    order by m.status, m.joined_at;
end $$;

revoke all on function public.community_member_list(bigint) from public, anon;
grant execute on function public.community_member_list(bigint) to authenticated;
