-- =============================================================================
-- 한마음ON  04_seed.sql  —  시연용 가상 데이터 (설계서 3장, 12.1)
-- 03_functions.sql 다음에 실행한다. 여러 번 실행해도 중복·충돌이 나지 않는다.
--
-- 모든 기관명·인명·수치는 가상 데이터다. 실제 개인정보를 넣지 않는다.
--
-- [먼저 할 일] 시연 계정 5개를 Supabase 대시보드에서 만든다.
--   Authentication → Users → Add user → Create new user, "Auto Confirm User" 체크
--     demo-admin@hanmaum.local   demo-hq@hanmaum.local    demo-org1@hanmaum.local
--     demo-org2@hanmaum.local    demo-worker@hanmaum.local
--   (이메일 = 사번@hanmaum.local, 설계서 4.4)
--   계정이 아직 없어도 이 파일은 실행된다. 그 경우 직원은 계정 연결 없이(user_id null) 들어가고
--   관리자 권한·공고 작성자 연결은 건너뛴다. 계정을 만든 뒤 이 파일을 한 번 더 실행하면 연결된다.
--
-- 계정 분리 (설계서 4.1): demo-admin·demo-hq·demo-org1·demo-org2 는 관리자(공무원) 계정이라 officials 에,
--   demo-worker 는 근로자(공무직)라 employees 에 넣는다. 관리자에게는 연가·복무 데이터가 없다.
--   이전 버전에서 관리자를 employees 에 넣었던 DB 는 2-0 단계가 자동으로 정리한다.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. 기관 트리: 본부 1 + 1차 기관 10 + 2차 기관 6 (설계서 10.3)
--    날씨 격자·측정소는 기관 단위 공개 데이터 조회용 예시값
-- -----------------------------------------------------------------------------
insert into public.organizations (name, level, parent_id, path, has_safety_committee, weather_nx, weather_ny, air_station)
values ('본부', 0, null, 'HQ', true, 60, 127, '중구')
on conflict (path) do update
  set name = excluded.name, has_safety_committee = excluded.has_safety_committee,
      weather_nx = excluded.weather_nx, weather_ny = excluded.weather_ny, air_station = excluded.air_station;

insert into public.organizations (name, level, parent_id, path, has_safety_committee, weather_nx, weather_ny, air_station)
select v.name, 1, (select id from public.organizations where path = 'HQ'), v.path, v.committee, v.nx, v.ny, v.station
from (values
  ('A기관', 'HQ.A', true,  60, 127, '중구'),
  ('B기관', 'HQ.B', true,  61, 125, '송파구'),
  ('C기관', 'HQ.C', false, 58, 125, '구로구'),
  ('D기관', 'HQ.D', false, 62, 126, '강동구'),
  ('E기관', 'HQ.E', true,  59, 127, '마포구'),
  ('F기관', 'HQ.F', false, 61, 127, '성동구'),
  ('G기관', 'HQ.G', false, 61, 128, '노원구'),
  ('H기관', 'HQ.H', false, 58, 126, '양천구'),
  ('I기관', 'HQ.I', false, 59, 125, '동작구'),
  ('J기관', 'HQ.J', false, 60, 128, '종로구')
) as v(name, path, committee, nx, ny, station)
on conflict (path) do update
  set name = excluded.name, has_safety_committee = excluded.has_safety_committee,
      weather_nx = excluded.weather_nx, weather_ny = excluded.weather_ny, air_station = excluded.air_station;

insert into public.organizations (name, level, parent_id, path, has_safety_committee, weather_nx, weather_ny, air_station)
select v.name, 2, p.id, v.path, false, p.weather_nx, p.weather_ny, p.air_station
from (values
  ('A-1기관', 'HQ.A.A1', 'HQ.A'),
  ('B-1기관', 'HQ.B.B1', 'HQ.B'),
  ('B-2기관', 'HQ.B.B2', 'HQ.B'),
  ('C-1기관', 'HQ.C.C1', 'HQ.C'),
  ('D-1기관', 'HQ.D.D1', 'HQ.D'),
  ('E-1기관', 'HQ.E.E1', 'HQ.E')
) as v(name, path, parent_path)
join public.organizations p on p.path = v.parent_path
on conflict (path) do update set name = excluded.name;


-- -----------------------------------------------------------------------------
-- 2-0. (이전 버전 DB 정리) 관리자 시연 계정을 근로자 명부에서 분리
--      관리자 4명의 근로자 행과 연가·복무 데이터(발생·거래·신청 등)를 지운다. 권한(role_grants)은 유지.
--      정리할 것이 없으면 아무 일도 하지 않는다.
-- -----------------------------------------------------------------------------
do $$
declare
  ids bigint[];
begin
  select array_agg(id) into ids from public.employees
  where employee_no in ('demo-admin', 'demo-hq', 'demo-org1', 'demo-org2');
  if ids is null then
    return;
  end if;
  alter table public.request_history disable trigger trg_block_change;
  delete from public.request_history
    where request_id in (select id from public.leave_requests where employee_id = any (ids));
  alter table public.request_history enable trigger trg_block_change;
  delete from public.leave_transactions where employee_id = any (ids);
  delete from public.leave_requests where employee_id = any (ids);
  delete from public.leave_entitlements where employee_id = any (ids);
  delete from public.leave_promotion_history
    where promotion_id in (select id from public.leave_promotion where employee_id = any (ids));
  delete from public.leave_promotion where employee_id = any (ids);
  delete from public.leave_compensation_payments
    where compensation_id in (select id from public.leave_compensation where employee_id = any (ids));
  delete from public.leave_compensation where employee_id = any (ids);
  delete from public.shifts where employee_id = any (ids);
  delete from public.attendance_records where employee_id = any (ids);
  delete from public.safety_training_completions where employee_id = any (ids);
  delete from public.union_time_off where employee_id = any (ids);
  delete from public.employees where id = any (ids);
  raise notice '관리자 시연 계정 %명을 근로자 명부에서 분리했습니다', array_length(ids, 1);
end $$;


-- -----------------------------------------------------------------------------
-- 2-1. 관리자(공무원) 계정 4명. 계정번호·이름·소속 기관만 (연가 정보 없음)
-- -----------------------------------------------------------------------------
insert into public.officials (official_no, name, org_id, must_change_password, user_id)
select v.official_no, v.name, o.id, false,
       (select u.id from auth.users u where lower(u.email) = lower(v.official_no) || '@hanmaum.local')
from (values
  ('demo-admin', '정관리', 'HQ.A'),
  ('demo-hq',    '한본부', 'HQ'),
  ('demo-org1',  '박일차', 'HQ.B'),
  ('demo-org2',  '최이차', 'HQ.B.B1')
) as v(official_no, name, org_path)
join public.organizations o on o.path = v.org_path
on conflict (official_no) do update
  set user_id = coalesce(excluded.user_id, public.officials.user_id)
  where public.officials.user_id is distinct from coalesce(excluded.user_id, public.officials.user_id);


-- -----------------------------------------------------------------------------
-- 2. 직원(근로자) 마스터: 시연 근로자 1명 + 가상 직원 10명
--    사번·이름·기관·직종·입사일만 저장 (민감정보 없음)
--    시연 계정은 auth.users 의 '사번@hanmaum.local' 계정과 자동 연결
-- -----------------------------------------------------------------------------
insert into public.employees (employee_no, name, org_id, job_type, hire_date, status, retire_date,
                              must_change_password, user_id)
select v.employee_no, v.name, o.id, v.job_type, v.hire_date::date, v.status, v.retire_date::date,
       v.must_change,
       (select u.id from auth.users u where lower(u.email) = lower(v.employee_no) || '@hanmaum.local')
from (values
  -- 시연 계정 (설계서 12.1: 비밀번호 변경 막음 → must_change_password false)
  ('demo-worker', '김현장', 'HQ.B.B1', '시설관리원', '2023-03-01', '재직', null,         false),
  -- 가상 직원 (로그인 계정 없음)
  ('E2026001',    '이가람', 'HQ.B.B1', '조리원',     '2026-06-01', '재직', null,         true),
  ('E2025001',    '서나래', 'HQ.B.B1', '환경미화원', '2025-03-01', '재직', null,         true),
  ('E2000001',    '윤다온', 'HQ.B.B2', '시설관리원', '2000-03-01', '재직', null,         true),
  ('E2021001',    '장마루', 'HQ.B',    '조리원',     '2021-03-01', '재직', null,         true),
  ('E2019001',    '임바다', 'HQ',      '행정실무원', '2019-09-01', '재직', null,         true),
  ('E2022001',    '조새벽', 'HQ.A',    '시설관리원', '2022-03-01', '재직', null,         true),
  ('E2017001',    '강소리', 'HQ.A.A1', '환경미화원', '2017-03-01', '재직', null,         true),
  ('E2024001',    '오하늘', 'HQ.C',    '조리원',     '2024-03-01', '재직', null,         true),
  ('E2016001',    '신한결', 'HQ.C.C1', '시설관리원', '2016-03-01', '재직', null,         true),
  ('E2012001',    '문여름', 'HQ.B.B2', '환경미화원', '2012-03-01', '퇴직', '2026-06-30', true)
) as v(employee_no, name, org_path, job_type, hire_date, status, retire_date, must_change)
join public.organizations o on o.path = v.org_path
on conflict (employee_no) do update
  set user_id = coalesce(excluded.user_id, public.employees.user_id)
  where public.employees.user_id is distinct from coalesce(excluded.user_id, public.employees.user_id);


-- -----------------------------------------------------------------------------
-- 3. 관리자 권한 (설계서 4.2 예시와 같은 범위). 계정이 있는 시연 관리자(officials)만.
-- -----------------------------------------------------------------------------
insert into public.role_grants (user_id, area, scope_path, scope_mode, memo)
select f.user_id, v.area, v.scope_path, v.scope_mode, '시연 계정'
from (values
  ('demo-admin', '시스템',   'HQ',      'subtree'),
  ('demo-hq',    '인사복무', 'HQ',      'self'),
  ('demo-hq',    '소통',     'HQ',      'self'),
  ('demo-hq',    '안전',     'HQ',      'self'),
  ('demo-org1',  '인사복무', 'HQ.B',    'subtree'),
  ('demo-org1',  '소통',     'HQ.B',    'subtree'),
  ('demo-org1',  '안전',     'HQ.B',    'subtree'),
  ('demo-org1',  '급여',     'HQ.B',    'subtree'),
  ('demo-org2',  '인사복무', 'HQ.B.B1', 'self'),
  ('demo-org2',  '소통',     'HQ.B.B1', 'self'),
  ('demo-org2',  '안전',     'HQ.B.B1', 'self')
) as v(official_no, area, scope_path, scope_mode)
join public.officials f on f.official_no = v.official_no
where f.user_id is not null
on conflict (user_id, area, scope_path) do nothing;


-- -----------------------------------------------------------------------------
-- 4. 정원 (2026년)
-- -----------------------------------------------------------------------------
insert into public.headcount_quotas (org_id, job_type, year, quota)
select o.id, v.job_type, 2026, v.quota
from (values
  ('HQ',      '행정실무원', 3),
  ('HQ.A',    '행정실무원', 2), ('HQ.A',    '시설관리원', 2),
  ('HQ.A.A1', '환경미화원', 2),
  ('HQ.B',    '행정실무원', 2), ('HQ.B',    '조리원',     2),
  ('HQ.B.B1', '행정실무원', 1), ('HQ.B.B1', '시설관리원', 2),
  ('HQ.B.B1', '조리원',     1), ('HQ.B.B1', '환경미화원', 2),
  ('HQ.B.B2', '시설관리원', 1), ('HQ.B.B2', '환경미화원', 2),
  ('HQ.C',    '조리원',     2),
  ('HQ.C.C1', '시설관리원', 1)
) as v(org_path, job_type, quota)
join public.organizations o on o.path = v.org_path
on conflict (org_id, job_type, year) do update set quota = excluded.quota;


-- -----------------------------------------------------------------------------
-- 5. 공휴일 (예시). 설·추석·대체공휴일 등 전체 목록은 특일 정보 API로 채운다 (설계서 8장).
-- -----------------------------------------------------------------------------
insert into public.holidays (date, name)
values
  ('2026-01-01', '1월1일'),
  ('2026-03-01', '삼일절'),
  ('2026-05-05', '어린이날'),
  ('2026-06-06', '현충일'),
  ('2026-08-15', '광복절'),
  ('2026-10-03', '개천절'),
  ('2026-10-09', '한글날'),
  ('2026-12-25', '기독탄신일')
on conflict (date) do update set name = excluded.name;


-- -----------------------------------------------------------------------------
-- 6. 근로조건 기준표 (전체 기관 기본값, 가상 기준)
-- -----------------------------------------------------------------------------
insert into public.work_rules (key, value, org_id, effective_from, description)
select v.key, v.value::jsonb, null, date '2026-01-01', v.description
from (values
  ('leave_base_date',      '"입사일"',                      '연차 기준일 방식 (입사일 / 회계연도)'),
  ('workdays',             '["월","화","수","목","금"]',    '기본 소정근로일'),
  ('public_holiday_off',   'true',                          '공휴일을 휴무일로 보고 연차 차감에서 제외'),
  ('half_day_unit',        '0.5',                           '반차 차감 단위(일)'),
  ('hours_per_day',        '8',                             '하루 소정근로시간. 시간 단위 연차 8시간 = 1일 차감'),
  ('leave_memo_notice',    '"사유에 건강 정보 등 민감한 내용을 적지 마세요."', '연차 신청 메모 안내 문구')
) as v(key, value, description)
where not exists (
  select 1 from public.work_rules w
  where w.key = v.key and w.org_id is null and w.effective_from = date '2026-01-01'
);


-- -----------------------------------------------------------------------------
-- 7. 연가 기준·발생·잔여 (설계서 5.2 계산 예시와 같은 값)
--    발생을 넣으면 트리거가 '발생' 거래를 만들고, 잔여일수는 거래 합계로 계산된다.
-- -----------------------------------------------------------------------------
insert into public.leave_entitlements (employee_id, leave_year, leave_type, granted_days,
                                       grant_date, effective_from, effective_to, rule_version)
select e.id, 2026, '연차', v.days, v.grant_date::date, v.grant_date::date,
       (v.grant_date::date + interval '1 year' - interval '1 day')::date, 'v1-시연'
from (values
  ('demo-worker', 16.0, '2026-03-01'),   -- 3년차: 15 + 1 (설계서 예시)
  ('E2026001',     5.0, '2026-11-01'),   -- 1년 미만, 개근 5개월 (설계서 예시)
  ('E2025001',    15.0, '2026-03-01'),   -- 1년 (설계서 예시)
  ('E2000001',    25.0, '2026-03-01'),   -- 25일 한도 (설계서 예시)
  ('E2021001',    17.0, '2026-03-01'),
  ('E2019001',    17.0, '2026-09-01'),
  ('E2022001',    16.0, '2026-03-01'),
  ('E2017001',    19.0, '2026-03-01'),
  ('E2024001',    15.0, '2026-03-01'),
  ('E2016001',    19.0, '2026-03-01')
) as v(employee_no, days, grant_date)
join public.employees e on e.employee_no = v.employee_no
on conflict (employee_id, leave_year, leave_type) do nothing;

-- 연차 신청 예시 (demo-worker)
--   승인 1건(1일) → 트리거가 '사용' 거래 생성 → 잔여 16 − 1 = 15일
--   대기 1건: 설계서 예시 2026-12-24(목)~12-28(월), 성탄절·주말 제외 2일
insert into public.leave_requests (employee_id, start_date, end_date, days, memo, status, approver_id, decided_at)
select e.id, v.start_date::date, v.end_date::date, v.days, v.memo, v.status,
       case when v.status = '승인' then (select user_id from public.officials where official_no = 'demo-org2') end,
       case when v.status = '승인' then timestamptz '2026-04-03 10:00+09' end
from (values
  ('demo-worker', '2026-04-10', '2026-04-10', 1.0, '개인 용무', '승인'),
  ('demo-worker', '2026-12-24', '2026-12-28', 2.0, '연말 휴가', '신청')
) as v(employee_no, start_date, end_date, days, memo, status)
join public.employees e on e.employee_no = v.employee_no
where not exists (
  select 1 from public.leave_requests r
  where r.employee_id = e.id and r.start_date = v.start_date::date
);

-- 연가보상 기준 예시 (가상 산식, 설계서 5.2.3)
insert into public.leave_compensation_rules (org_id, job_type, effective_from, effective_to, eligible_leave_type,
                                             max_days, carryover_rule, exclusion_rule, rate_formula, rate_base_date)
select null, null, date '2026-01-01', date '2026-12-31', '연차',
       10, '이월 없음(가상)', '사용촉진 절차 완료분 제외(가상)',
       '1일 통상임금(가상 산식)', '연도 말일 기준(가상)'
where not exists (
  select 1 from public.leave_compensation_rules
  where org_id is null and job_type is null and effective_from = date '2026-01-01'
);


-- -----------------------------------------------------------------------------
-- 8. 공고 예시 (설계서 5.3)
--    전체 공고는 시스템 관리자, 기관 공고는 B기관 관리자 명의
-- -----------------------------------------------------------------------------
insert into public.notices (type, title, body, link_url, is_global, pinned, start_at, end_at, author_id, display_name)
select v.type, v.title, v.body, v.link_url, v.is_global, v.pinned,
       v.start_at::timestamptz, v.end_at::timestamptz,
       (select user_id from public.officials where official_no = v.author_no),
       v.display_name
from (values
  ('전체',   '한마음ON 시범 운영 안내',
   '공무직 통합 업무포털 한마음ON 시범 운영을 시작합니다. 모든 데이터는 시연용 가상 데이터입니다.',
   null, true,  true,  '2026-11-27 09:00+09', null, 'demo-admin', '전체 공지'),
  ('일반',   '12월 연가 사용 계획 제출 안내',
   'B기관 및 소속 기관 직원은 12월 연가 사용 계획을 제출해 주시기 바랍니다.',
   null, false, false, '2026-11-27 09:00+09', '2026-12-15 18:00+09', 'demo-org1', 'B기관'),
  ('안전',   '동절기 한파 대비 안전수칙 안내',
   '체감온도가 낮은 날에는 옥외 작업 시간을 줄이고 휴식을 자주 취하세요.',
   'https://www.kosha.or.kr', false, false, '2026-11-28 09:00+09', null, 'demo-org1', 'B기관'),
  ('산안위', '4분기 산업안전보건위원회 회의 결과',
   '4분기 산업안전보건위원회 회의 결과를 안내합니다. (가상 공고)',
   null, false, false, '2026-11-28 09:00+09', null, 'demo-org1', 'B기관')
) as v(type, title, body, link_url, is_global, pinned, start_at, end_at, author_no, display_name)
where not exists (select 1 from public.notices n where n.title = v.title);

-- 공고 대상 기관 (산안위 공고는 산안위 설치 기관인 B기관만)
insert into public.notice_targets (notice_id, org_id)
select n.id, o.id
from (values
  ('12월 연가 사용 계획 제출 안내',      'HQ.B'),
  ('12월 연가 사용 계획 제출 안내',      'HQ.B.B1'),
  ('12월 연가 사용 계획 제출 안내',      'HQ.B.B2'),
  ('동절기 한파 대비 안전수칙 안내',     'HQ.B.B1'),
  ('4분기 산업안전보건위원회 회의 결과', 'HQ.B')
) as v(title, org_path)
join public.notices n on n.title = v.title
join public.organizations o on o.path = v.org_path
on conflict (notice_id, org_id) do nothing;


-- -----------------------------------------------------------------------------
-- 9. 안전교육 예시
-- -----------------------------------------------------------------------------
insert into public.safety_trainings (org_id, title, description, link_url, start_date, due_date, created_by)
select (select id from public.organizations where path = v.org_path),
       v.title, v.description, v.link_url, v.start_date::date, v.due_date::date,
       (select user_id from public.officials where official_no = v.author_no)
from (values
  (null,   '2026년 하반기 정기 안전보건교육', '전 직원 대상 정기 안전보건교육입니다. (가상)',
   'https://www.kosha.or.kr', '2026-10-01', '2026-12-31', 'demo-admin'),
  ('HQ.B', 'B기관 동절기 안전교육',          '한파·빙판길 대비 안전교육입니다. (가상)',
   null, '2026-11-15', '2026-12-15', 'demo-org1')
) as v(org_path, title, description, link_url, start_date, due_date, author_no)
where not exists (select 1 from public.safety_trainings t where t.title = v.title);

-- demo-worker 는 정기 교육 이수 완료, B기관 교육은 미이수 상태로 둔다
insert into public.safety_training_completions (training_id, employee_id, completed_at, confirmed_by)
select t.id, e.id, timestamptz '2026-11-20 14:00+09',
       (select user_id from public.officials where official_no = 'demo-org2')
from public.safety_trainings t
join public.employees e on e.employee_no = 'demo-worker'
where t.title = '2026년 하반기 정기 안전보건교육'
on conflict (training_id, employee_id) do nothing;


-- -----------------------------------------------------------------------------
-- 10. (이전 버전 DB 정리) 신청 상태·처리 이력 맞추기 (설계서 5.2.7)
--     승인 후 취소였던 '취소'(사용 후 '취소' 거래가 있는 건) → '승인취소'
--     처리 이력이 없는 신청에 기본 이력을 채운다. 이미 있으면 아무 일도 하지 않는다.
-- -----------------------------------------------------------------------------
alter table public.leave_requests disable trigger trg_request_history;
update public.leave_requests r set status = '승인취소'
where r.status = '취소'
  and exists (select 1 from public.leave_transactions t
              where t.transaction_type = '취소' and t.source_id = r.id);
alter table public.leave_requests enable trigger trg_request_history;

insert into public.request_history (request_id, from_status, to_status, actor_id, actor_kind, reason, at)
select r.id, null, '신청', e.user_id, '근로자', null, r.created_at
from public.leave_requests r join public.employees e on e.id = r.employee_id
where not exists (select 1 from public.request_history h where h.request_id = r.id);

insert into public.request_history (request_id, from_status, to_status, actor_id, actor_kind, reason, at)
select r.id, '신청', case when r.status = '승인취소' then '승인' else r.status end,
       case when r.status = '취소' then e.user_id else r.approver_id end,
       case when r.status = '취소' then '근로자' else '관리자' end,
       r.decision_reason, coalesce(r.decided_at, r.updated_at)
from public.leave_requests r join public.employees e on e.id = r.employee_id
where r.status <> '신청'
  and not exists (select 1 from public.request_history h where h.request_id = r.id and h.to_status <> '신청');

insert into public.request_history (request_id, from_status, to_status, actor_id, actor_kind, reason, at)
select r.id, '승인', '승인취소', r.approver_id, '관리자', r.decision_reason, coalesce(r.decided_at, r.updated_at)
from public.leave_requests r
where r.status = '승인취소'
  and not exists (select 1 from public.request_history h where h.request_id = r.id and h.to_status = '승인취소');


-- -----------------------------------------------------------------------------
-- 확인용: 아래를 실행하면 시연 계정 연결 상태를 볼 수 있다.
--   select '근로자' as 구분, employee_no as 번호, user_id is not null as 계정연결 from public.employees
--   where employee_no like 'demo-%'
--   union all
--   select '관리자', official_no, user_id is not null from public.officials order by 1, 2;
-- -----------------------------------------------------------------------------
