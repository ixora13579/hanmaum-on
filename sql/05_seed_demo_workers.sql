-- =============================================================================
-- 한마음ON  05_seed_demo_workers.sql  —  가상 근로자 demo-worker1 ~ demo-worker20 (시연·테스트 전용)
-- 실행 순서: 01_tables → 02_rls → 03_functions → 04_seed → 05_seed_demo_workers
--
-- * 100% 가상 데이터. 이름은 '시연근로자NN' 형식이며 연락처·주소·주민번호 등은 없다.
-- * 기존 demo-worker(04_seed)와 그 데이터는 읽기만 하고 바꾸지 않는다.
-- * 여러 번 실행해도 같은 상태가 된다 (on conflict / not exists 로 멱등).
-- * 비밀번호·인증정보를 담지 않는다. 로그인 계정은 scripts/create_demo_auth_users.py 또는
--   대시보드로 따로 만든다 (이메일 = 사번@hanmaum.local, 설계서 4.4).
--   계정이 아직 없어도 실행되며, 계정을 만든 뒤 다시 실행하면 user_id 가 연결된다.
-- * 연가 발생 일수·차감 일수는 core/rules.py 로 계산한 값이다 (tests/test_demo_workers_seed.py 가 대조).
--
-- 근무형태: employees 에 근무형태 컬럼이 없으므로 직종(job_type)과 근무표(shifts)로만 표현한다.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 0. 안전장치: 04_seed 시연 데이터가 있는 DB(개발·시연)에서만 실행
-- -----------------------------------------------------------------------------
do $$
begin
  if not exists (select 1 from public.officials where official_no = 'demo-admin')
     or not exists (select 1 from public.employees where employee_no = 'demo-worker') then
    raise exception '04_seed 시연 데이터(demo-admin, demo-worker)가 없는 DB입니다. 운영 DB일 수 있어 실행을 중단합니다.';
  end if;
  if exists (select 1 from public.organizations where path not like 'HQ%') then
    raise exception '시연용 기관 트리(HQ…)가 아닌 기관이 있습니다. 실행을 중단합니다.';
  end if;
end $$;


-- -----------------------------------------------------------------------------
-- 1. 직원 마스터 20명 (기관·직종·입사일이 모두 다름. demo-worker20 은 퇴직자 시나리오)
-- -----------------------------------------------------------------------------
insert into public.employees (employee_no, name, org_id, job_type, hire_date, status, retire_date,
                              must_change_password, user_id)
select v.employee_no, v.name, o.id, v.job_type, v.hire_date::date, v.status, v.retire_date::date,
       false,
       (select u.id from auth.users u where lower(u.email) = lower(v.employee_no) || '@hanmaum.local')
from (values
  ('demo-worker1',  '시연근로자01', 'HQ',      '행정실무원', '2016-04-01', '재직', null),
  ('demo-worker2',  '시연근로자02', 'HQ',      '시설관리원', '2024-07-01', '재직', null),
  ('demo-worker3',  '시연근로자03', 'HQ.B',    '조리원',     '2019-05-01', '재직', null),
  ('demo-worker4',  '시연근로자04', 'HQ.B',    '행정실무원', '2026-02-02', '재직', null),
  ('demo-worker5',  '시연근로자05', 'HQ.B.B1', '시설관리원', '2023-03-01', '재직', null),
  ('demo-worker6',  '시연근로자06', 'HQ.B.B1', '조리원',     '2025-03-01', '재직', null),
  ('demo-worker7',  '시연근로자07', 'HQ.B.B1', '경비원',     '2021-09-01', '재직', null),
  ('demo-worker8',  '시연근로자08', 'HQ.B.B2', '환경미화원', '2000-03-01', '재직', null),
  ('demo-worker9',  '시연근로자09', 'HQ.B.B2', '조리원',     '2018-01-02', '재직', null),
  ('demo-worker10', '시연근로자10', 'HQ.A',    '행정실무원', '2022-06-01', '재직', null),
  ('demo-worker11', '시연근로자11', 'HQ.A.A1', '환경미화원', '2013-10-01', '재직', null),
  ('demo-worker12', '시연근로자12', 'HQ.C',    '시설관리원', '2020-11-02', '재직', null),
  ('demo-worker13', '시연근로자13', 'HQ.C.C1', '조리원',     '2026-06-01', '재직', null),
  ('demo-worker14', '시연근로자14', 'HQ.D',    '경비원',     '2017-08-01', '재직', null),
  ('demo-worker15', '시연근로자15', 'HQ.D.D1', '행정실무원', '2024-03-04', '재직', null),
  ('demo-worker16', '시연근로자16', 'HQ.E',    '조리원',     '2011-03-02', '재직', null),
  ('demo-worker17', '시연근로자17', 'HQ.E.E1', '환경미화원', '2025-09-01', '재직', null),
  ('demo-worker18', '시연근로자18', 'HQ.F',    '시설관리원', '2019-10-01', '재직', null),
  ('demo-worker19', '시연근로자19', 'HQ.G',    '행정실무원', '2021-03-01', '재직', null),
  ('demo-worker20', '시연근로자20', 'HQ.H',    '시설관리원', '2015-03-02', '퇴직', '2026-09-30')
) as v(employee_no, name, org_path, job_type, hire_date, status, retire_date)
join public.organizations o on o.path = v.org_path
on conflict (employee_no) do update
  set user_id = coalesce(excluded.user_id, public.employees.user_id)
  where public.employees.user_id is distinct from coalesce(excluded.user_id, public.employees.user_id);


-- -----------------------------------------------------------------------------
-- 2. 2026년 연가 발생 (core/rules.py annual_leave_days 계산값)
--    발생을 넣으면 03_functions 트리거가 '발생' 거래를 만든다.
-- -----------------------------------------------------------------------------
insert into public.leave_entitlements (employee_id, leave_year, leave_type, granted_days,
                                       grant_date, effective_from, effective_to, rule_version)
select e.id, 2026, '연차', v.days, v.grant_date::date, v.grant_date::date,
       (v.grant_date::date + interval '1 year' - interval '1 day')::date, 'v1-시연'
from (values
  ('demo-worker1',  19.0, '2026-04-01'),   -- 10년: 15 + 4
  ('demo-worker2',  15.0, '2026-07-01'),   -- 2년
  ('demo-worker3',  18.0, '2026-05-01'),   -- 7년: 15 + 3
  ('demo-worker4',   9.0, '2026-11-02'),   -- 1년 미만, 개근 9개월
  ('demo-worker5',  16.0, '2026-03-01'),   -- 3년: 15 + 1
  ('demo-worker6',  15.0, '2026-03-01'),   -- 1년
  ('demo-worker7',  17.0, '2026-09-01'),   -- 5년: 15 + 2
  ('demo-worker8',  25.0, '2026-03-01'),   -- 26년: 25일 한도
  ('demo-worker9',  18.0, '2026-01-02'),   -- 8년: 15 + 3
  ('demo-worker10', 16.0, '2026-06-01'),   -- 4년: 15 + 1
  ('demo-worker11', 21.0, '2026-10-01'),   -- 13년: 15 + 6
  ('demo-worker12', 17.0, '2026-11-02'),   -- 6년: 15 + 2
  ('demo-worker13',  5.0, '2026-11-01'),   -- 1년 미만, 개근 5개월
  ('demo-worker14', 19.0, '2026-08-01'),   -- 9년: 15 + 4
  ('demo-worker15', 15.0, '2026-03-04'),   -- 2년
  ('demo-worker16', 22.0, '2026-03-02'),   -- 15년: 15 + 7
  ('demo-worker17', 15.0, '2026-09-01'),   -- 1년
  ('demo-worker18', 18.0, '2026-10-01'),   -- 7년: 15 + 3
  ('demo-worker19', 17.0, '2026-03-01'),   -- 5년: 15 + 2
  ('demo-worker20', 20.0, '2026-03-02')    -- 11년: 15 + 5 (2026-09-30 퇴직)
) as v(employee_no, days, grant_date)
join public.employees e on e.employee_no = v.employee_no
on conflict (employee_id, leave_year, leave_type) do nothing;


-- -----------------------------------------------------------------------------
-- 3. 복무 이력 (사람마다 다르게: 승인·대기·반려·승인 전 취소·승인 후 취소·반차)
--    days 는 core/rules.py count_leave_days 계산값 (2026 공휴일 반영)
--    처리자는 그 기관을 관할하는 시연 관리자(계정이 있을 때), 없으면 null
--    한 직원의 같은 시작일 신청이 이미 있으면 넣지 않는다 (멱등)
--    순서: 승인 → 반려·취소 → 대기 (대기 신청의 잔여 검사가 승인 반영 후 이뤄지도록)
-- -----------------------------------------------------------------------------
insert into public.leave_requests (employee_id, start_date, end_date, half_day, days, memo, status,
                                   approver_id, decided_at)
select e.id, v.start_date::date, v.end_date::date, v.half_day, v.days, v.memo, v.status,
       case when v.status in ('승인', '반려') then (
         select a.user_id from public.officials a
         where a.official_no = case
           when o.path = 'HQ.B.B1' then 'demo-org2'
           when o.path in ('HQ.B', 'HQ.B.B2') then 'demo-org1'
           when o.path = 'HQ' then 'demo-hq'
         end) end,
       case when v.status in ('승인', '반려') then (v.start_date::date - 3)::timestamptz + interval '10 hours' end
from (values
  -- seq, 사번, 시작, 종료, 반차, 일수, 메모, 최종상태
  (1,  'demo-worker1',  '2026-05-11', '2026-05-11', null,   1.0, '개인 용무',   '승인'),
  (2,  'demo-worker3',  '2026-08-03', '2026-08-05', null,   3.0, '여름 휴가',   '승인'),
  (3,  'demo-worker5',  '2026-06-15', '2026-06-15', null,   1.0, '개인 용무',   '승인'),   -- 아래에서 승인 후 취소
  (4,  'demo-worker7',  '2026-09-14', '2026-09-15', null,   2.0, '교대 휴무 연결', '승인'),
  (5,  'demo-worker8',  '2026-04-20', '2026-04-24', null,   5.0, '가족 행사',   '승인'),
  (6,  'demo-worker10', '2026-06-15', '2026-06-15', '오후', 0.5, '반차',        '승인'),
  (7,  'demo-worker11', '2026-10-19', '2026-10-23', null,   5.0, '가을 휴가',   '승인'),
  (8,  'demo-worker11', '2026-11-02', '2026-11-02', null,   1.0, '개인 용무',   '승인'),
  (9,  'demo-worker14', '2026-08-24', '2026-08-27', null,   4.0, '여름 휴가',   '승인'),
  (10, 'demo-worker16', '2026-06-08', '2026-06-12', null,   5.0, '가족 여행',   '승인'),
  (11, 'demo-worker17', '2026-11-16', '2026-11-16', null,   1.0, '개인 용무',   '승인'),
  (12, 'demo-worker18', '2026-10-13', '2026-10-14', null,   2.0, '개인 용무',   '승인'),
  (13, 'demo-worker20', '2026-08-10', '2026-08-11', null,   2.0, '개인 용무',   '승인'),
  (14, 'demo-worker2',  '2026-07-03', '2026-07-03', null,   1.0, '개인 용무',   '반려'),
  (15, 'demo-worker12', '2026-11-09', '2026-11-09', null,   1.0, '개인 용무',   '반려'),
  (16, 'demo-worker19', '2026-09-07', '2026-09-07', null,   1.0, '개인 용무',   '반려'),
  (17, 'demo-worker6',  '2026-10-12', '2026-10-12', null,   1.0, '일정 변경',   '취소'),   -- 승인 전 본인 취소
  (18, 'demo-worker15', '2026-08-21', '2026-08-21', null,   1.0, '일정 변경',   '취소'),
  (19, 'demo-worker1',  '2026-12-21', '2026-12-22', null,   2.0, '연말 휴가',   '신청'),
  (20, 'demo-worker4',  '2026-12-07', '2026-12-07', '오전', 0.5, '반차',        '신청'),
  (21, 'demo-worker9',  '2026-12-28', '2026-12-28', null,   1.0, '연말 휴가',   '신청'),
  (22, 'demo-worker13', '2026-12-04', '2026-12-04', null,   1.0, '개인 용무',   '신청'),
  (23, 'demo-worker16', '2026-12-14', '2026-12-18', null,   5.0, '연말 휴가',   '신청'),
  (24, 'demo-worker19', '2026-12-31', '2026-12-31', null,   1.0, '연말 휴가',   '신청')
) as v(seq, employee_no, start_date, end_date, half_day, days, memo, status)
join public.employees e on e.employee_no = v.employee_no
join public.organizations o on o.id = e.org_id
where not exists (
  select 1 from public.leave_requests r
  where r.employee_id = e.id and r.start_date = v.start_date::date
)
order by v.seq;

-- demo-worker5: 승인 후 취소 시나리오 (트리거가 '취소' 거래 생성). 이미 취소됐으면 아무 일도 없다.
update public.leave_requests r
set status = '승인취소', decided_at = timestamptz '2026-06-13 09:00+09', decision_reason = '근무 일정 변경 (시연)'
from public.employees e
where e.id = r.employee_id and e.employee_no = 'demo-worker5'
  and r.start_date = date '2026-06-15' and r.status = '승인';


-- -----------------------------------------------------------------------------
-- 3-1. 연차 외 복무 신청 예시 (설계서 5.2.7: 병가·공가·특별휴가·육아시간·출장·교육·조합활동)
--      demo-worker7 은 근로시간면제자로 지정 (조합활동 신청 자격, 2026년 연 200시간·가상)
--      사유·메모에 건강정보를 적지 않는다 (병가도 메모 없음)
-- -----------------------------------------------------------------------------
insert into public.union_time_off (employee_id, valid_from, valid_to, yearly_hours, memo)
select e.id, date '2026-01-01', date '2026-12-31', 200, '시연용 근로시간면제자 지정'
from public.employees e where e.employee_no = 'demo-worker7'
on conflict (employee_id, valid_from) do nothing;

insert into public.leave_requests (employee_id, request_type, start_date, end_date, days, hours,
                                   start_time, end_time, place, purpose, timing, late_reason, status,
                                   approver_id, decided_at)
select e.id, v.request_type, v.d::date, coalesce(v.d2, v.d)::date, v.days, v.hours,
       v.t1::time, v.t2::time, v.place, v.purpose, v.timing, v.late_reason, v.status,
       case when v.status = '승인' then (
         select a.user_id from public.officials a
         where a.official_no = case
           when o.path = 'HQ.B.B1' then 'demo-org2'
           when o.path in ('HQ.B', 'HQ.B.B2') then 'demo-org1'
           when o.path = 'HQ' then 'demo-hq'
         end) end,
       case when v.status = '승인' then (v.d::date - 2)::timestamptz + interval '10 hours' end
from (values
  ('demo-worker5',  '병가(유급)',          '2026-09-21', '2026-09-22', 2.0, null, null,    null,    null,           null,              '사전', null,               '승인'),
  ('demo-worker6',  '교육',                '2026-11-10', null,         1.0, null, null,    null,    '본부 교육장',  '조리 위생 교육',  '사전', null,               '승인'),
  ('demo-worker7',  '조합활동',            '2026-12-03', null,         0,   2.0,  '14:00', '16:00', 'B기관 회의실', '노사협의 준비',   '사전', null,               '신청'),
  ('demo-worker9',  '출장',                '2026-12-09', null,         1.0, null, null,    null,    'B기관',        '급식 기기 점검 지원', '사전', null,           '신청'),
  ('demo-worker3',  '공가(건강검진)',      '2026-10-07', null,         0,   4.0,  '09:00', '13:00', null,           null,              '사전', null,               '승인'),
  ('demo-worker10', '육아시간',            '2026-11-24', null,         0,   2.0,  '16:00', '18:00', null,           null,              '사전', null,               '승인'),
  ('demo-worker8',  '경조사휴가',          '2026-12-10', '2026-12-11', 2.0, null, null,    null,    null,           null,              '사전', null,               '신청'),
  ('demo-worker5',  '공가(예비군·민방위)', '2026-11-20', null,         0,   4.0,  '09:00', '13:00', null,           null,              '사후', '훈련 당일 소집 통지를 받아 사전 신청하지 못함', '신청')
) as v(employee_no, request_type, d, d2, days, hours, t1, t2, place, purpose, timing, late_reason, status)
join public.employees e on e.employee_no = v.employee_no
join public.organizations o on o.id = e.org_id
where not exists (
  select 1 from public.leave_requests r
  where r.employee_id = e.id and r.start_date = v.d::date
);


-- 시간 단위 연차 예시: demo-worker3 2시간 조퇴 (8시간 = 1일 → 0.25일 차감)
insert into public.leave_requests (employee_id, request_type, start_date, end_date, days, hours,
                                   start_time, end_time, time_kind, timing, status, approver_id, decided_at)
select e.id, '연차', date '2026-11-25', date '2026-11-25', 0.25, 2, time '16:00', time '18:00', '조퇴', '사전', '승인',
       (select user_id from public.officials where official_no = 'demo-org1'), timestamptz '2026-11-24 10:00+09'
from public.employees e
where e.employee_no = 'demo-worker3'
  and not exists (select 1 from public.leave_requests r where r.employee_id = e.id and r.start_date = date '2026-11-25');


-- -----------------------------------------------------------------------------
-- 3-2. 증명서 발급 신청 예시 (설계서 5.2.8). 발급번호 S 는 시드용 (앱 발급은 HM-연도-신청번호)
-- -----------------------------------------------------------------------------
insert into public.certificate_requests (employee_id, cert_type, purpose, submit_to, copies, status,
                                         issue_no, issued_by, issued_at)
select e.id, v.cert_type, v.purpose, v.submit_to, v.copies, v.status, v.issue_no,
       case when v.status = '발급' then (select user_id from public.officials where official_no = 'demo-org2') end,
       case when v.status = '발급' then timestamptz '2026-11-20 10:00+09' end
from (values
  ('demo-worker6', '재직증명서', '금융기관 제출', '시연은행', 1, '발급', 'HM-2026-S00001'),
  ('demo-worker5', '경력증명서', '경력 확인',     '시연기관', 1, '신청', null)
) as v(employee_no, cert_type, purpose, submit_to, copies, status, issue_no)
join public.employees e on e.employee_no = v.employee_no
where not exists (
  select 1 from public.certificate_requests c
  where c.employee_id = e.id and c.cert_type = v.cert_type and c.purpose = v.purpose
);


-- -----------------------------------------------------------------------------
-- 4. 근무표 (교대근무자 demo-worker7, demo-worker14: 2026-12-01 ~ 12-07)
-- -----------------------------------------------------------------------------
insert into public.shifts (employee_id, date, shift_type)
select e.id, v.d::date, v.shift_type
from (values
  ('demo-worker7',  '2026-12-01', '주간'), ('demo-worker7',  '2026-12-02', '주간'),
  ('demo-worker7',  '2026-12-03', '야간'), ('demo-worker7',  '2026-12-04', '야간'),
  ('demo-worker7',  '2026-12-05', '휴무'), ('demo-worker7',  '2026-12-06', '휴무'),
  ('demo-worker7',  '2026-12-07', '당직'),
  ('demo-worker14', '2026-12-01', '야간'), ('demo-worker14', '2026-12-02', '휴무'),
  ('demo-worker14', '2026-12-03', '주간'), ('demo-worker14', '2026-12-04', '주간'),
  ('demo-worker14', '2026-12-05', '당직'), ('demo-worker14', '2026-12-06', '휴무'),
  ('demo-worker14', '2026-12-07', '야간')
) as v(employee_no, d, shift_type)
join public.employees e on e.employee_no = v.employee_no
on conflict (employee_id, date) do nothing;


-- -----------------------------------------------------------------------------
-- 확인용
--   select employee_no, user_id is not null as 계정연결 from public.employees
--   where employee_no like 'demo-worker%' order by length(employee_no), employee_no;
-- -----------------------------------------------------------------------------
