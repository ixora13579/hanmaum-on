-- =============================================================================
-- 한마음ON  01_tables.sql  —  테이블·제약조건·인덱스 (설계서 6.1, 6.2)
-- 실행 순서: 01_tables → 02_rls → 03_functions → 04_seed → 05_seed_demo_workers  (Supabase SQL Editor)
-- 여러 번 실행해도 안전하도록 if not exists 를 사용한다.
--
-- 개인정보 원칙 (설계서 2장, 7장)
--   주민등록번호·집 주소·계좌번호·건강 정보·위치정보·생체정보 컬럼은 만들지 않는다.
--   organizations 의 weather_nx/ny·air_station 은 "기관" 날씨 조회용 값이며 개인 위치가 아니다.
--
-- 코드 값은 설계서 용어를 그대로 쓴다 (예: 업무 영역 '인사복무', 직원 상태 '재직'/'퇴직').
-- =============================================================================

-- 내부 도우미 함수용 스키마. Supabase API(PostgREST)에 노출되지 않는다.
create schema if not exists app;
grant usage on schema app to anon, authenticated;

-- 현재 로그인 사용자 id. Supabase 전용 auth.uid()는 이 함수 안에서만 쓴다 (설계서 6.3, 11.2).
-- 컬럼 기본값에서 쓰므로 테이블보다 먼저 만든다.
create or replace function app.app_user_id()
returns uuid
language sql
stable
as $$
  select auth.uid()
$$;


-- -----------------------------------------------------------------------------
-- 1. 조직·직원·권한
-- -----------------------------------------------------------------------------

-- 기관 트리 (본부 level 0 / 1차 기관 level 1 / 2차 기관 level 2)
create table if not exists public.organizations (
    id                    bigint generated always as identity primary key,
    name                  text        not null,
    level                 smallint    not null check (level in (0, 1, 2)),
    parent_id             bigint      references public.organizations (id),
    path                  text        not null unique
                                      check (path ~ '^HQ(\.[A-Za-z0-9]+)*$'),   -- 예: HQ, HQ.A, HQ.A.A1
    has_safety_committee  boolean     not null default false,                   -- 산안위 설치 여부
    weather_nx            integer,                                              -- 기관 기상 격자 X
    weather_ny            integer,                                              -- 기관 기상 격자 Y
    air_station           text,                                                 -- 기관 대기 측정소명
    is_active             boolean     not null default true,
    created_at            timestamptz not null default now(),
    updated_at            timestamptz not null default now(),
    constraint organizations_root_chk check ((level = 0) = (parent_id is null))
);
create index if not exists organizations_parent_idx on public.organizations (parent_id);

-- 직원 기본정보. 연락처·주소·주민번호 없음.
-- user_id 는 로그인 계정(auth.users)과 연결. 계정이 없는 가상 직원은 null.
create table if not exists public.employees (
    id                     bigint generated always as identity primary key,
    user_id                uuid        unique references auth.users (id) on delete set null,
    employee_no            text        not null unique
                                       check (employee_no ~ '^[A-Za-z0-9-]{3,20}$'),   -- 사번
    name                   text        not null check (char_length(name) between 1 and 50),
    org_id                 bigint      not null references public.organizations (id),
    job_type               text        not null,                                        -- 직종
    hire_date              date        not null,
    status                 text        not null default '재직' check (status in ('재직', '퇴직')),
    retire_date            date,
    must_change_password   boolean     not null default true,
    privacy_notice_ack_at  timestamptz,                                                 -- 개인정보 처리 안내 확인 시각
    created_at             timestamptz not null default now(),
    updated_at             timestamptz not null default now(),
    constraint employees_retire_chk check (
        (status = '재직' and retire_date is null) or
        (status = '퇴직' and retire_date is not null and retire_date >= hire_date)
    )
);
create index if not exists employees_org_idx    on public.employees (org_id);
create index if not exists employees_status_idx on public.employees (status);

-- 관리자 계정 (공무원). 근로자(공무직) 명부인 employees 와 완전히 분리한다.
--   공무원 개인 연가는 별도 시스템에서 관리하므로 연가·복무 데이터를 두지 않는다.
--   관리자 권한(role_grants)은 이 테이블의 재직 계정에만 부여할 수 있다 (03_functions 트리거).
--   한 로그인 계정은 employees 와 officials 중 한 곳에만 연결된다 (03_functions 트리거).
create table if not exists public.officials (
    id                     bigint generated always as identity primary key,
    user_id                uuid        unique references auth.users (id) on delete set null,
    official_no            text        not null unique
                                       check (official_no ~ '^[A-Za-z0-9-]{3,20}$'),   -- 관리자 계정번호
    name                   text        not null check (char_length(name) between 1 and 50),
    org_id                 bigint      not null references public.organizations (id),
    status                 text        not null default '재직' check (status in ('재직', '퇴직')),
    must_change_password   boolean     not null default true,
    privacy_notice_ack_at  timestamptz,
    created_at             timestamptz not null default now(),
    updated_at             timestamptz not null default now()
);
create index if not exists officials_org_idx on public.officials (org_id);

-- 관리자 권한 = 업무 영역 + 기준 기관 경로 + 범위 방식 (설계서 4.2)
create table if not exists public.role_grants (
    id          bigint generated always as identity primary key,
    user_id     uuid        not null references auth.users (id) on delete cascade,
    area        text        not null check (area in ('인사복무', '안전', '소통', '급여', '시스템')),
    scope_path  text        not null references public.organizations (path) on update cascade,
    scope_mode  text        not null check (scope_mode in ('self', 'subtree')),
    granted_by  uuid        references auth.users (id) on delete set null,
    granted_at  timestamptz not null default now(),
    expires_at  timestamptz,
    memo        text,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    constraint role_grants_unique unique (user_id, area, scope_path),
    -- 본부 관리자는 반드시 self (subtree면 전 기관이 됨). 시스템 권한만 예외.
    constraint role_grants_hq_self_chk check (
        not (scope_path = 'HQ' and scope_mode = 'subtree' and area <> '시스템')
    ),
    constraint role_grants_expiry_chk check (expires_at is null or expires_at > granted_at)
);
create index if not exists role_grants_user_idx on public.role_grants (user_id);

-- 정원 (현원은 employees 에서 집계)
create table if not exists public.headcount_quotas (
    org_id      bigint      not null references public.organizations (id),
    job_type    text        not null,
    year        integer     not null check (year between 2000 and 2100),
    quota       integer     not null check (quota >= 0),
    updated_at  timestamptz not null default now(),
    primary key (org_id, job_type, year)
);


-- -----------------------------------------------------------------------------
-- 2. 근로조건·휴일
-- -----------------------------------------------------------------------------

-- 공휴일 (특일 정보 API로 연 1회 갱신)
create table if not exists public.holidays (
    date               date    primary key,
    name               text    not null,
    is_public_holiday  boolean not null default true
);

-- 근로조건 기준표. org_id 가 null 이면 전체 기관 기본값.
create table if not exists public.work_rules (
    id              bigint generated always as identity primary key,
    key             text        not null,
    value           jsonb       not null,
    org_id          bigint      references public.organizations (id),
    effective_from  date        not null default current_date,
    description     text,
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now()
);
create unique index if not exists work_rules_key_uidx
    on public.work_rules (key, coalesce(org_id, 0), effective_from);


-- -----------------------------------------------------------------------------
-- 3. 연가·복무 (설계서 5.2)
-- -----------------------------------------------------------------------------

-- 연차 신청. memo 에 건강 등 민감한 사유를 쓰지 않도록 화면에서 안내한다.
create table if not exists public.leave_requests (
    id           bigint generated always as identity primary key,
    employee_id  bigint       not null references public.employees (id),
    start_date   date         not null,
    end_date     date         not null,
    half_day     text         check (half_day in ('오전', '오후')),
    days         numeric(4,1) not null check (days > 0),
    memo         text         check (char_length(memo) <= 200),
    status       text         not null default '신청' check (status in ('신청', '승인', '반려', '취소')),
    approver_id  uuid         references auth.users (id) on delete set null,
    decided_at   timestamptz,
    created_at   timestamptz  not null default now(),
    updated_at   timestamptz  not null default now(),
    constraint leave_requests_period_chk check (end_date >= start_date),
    constraint leave_requests_half_chk check (
        half_day is null or (start_date = end_date and days = 0.5)
    )
);
create index if not exists leave_requests_employee_idx on public.leave_requests (employee_id, start_date);
create index if not exists leave_requests_status_idx   on public.leave_requests (status);

-- -----------------------------------------------------------------------------
-- 3-1. 휴가·복무 신청 통합 (설계서 5.2.7)
--   모든 유형(연가·법정/약정휴가·특별휴가·병가·공가·육아시간·출장·교육·조합활동·기타)을
--   근로자가 직접 신청하고 관리자가 승인·반려한다. 신청 테이블은 leave_requests 하나를 쓴다.
--   유형별 단위·차감·증빙·자격·한도는 아래 기준표(설정값)로 관리한다. 수치는 시연용 가상 기준이며
--   실제 운영에서는 단체협약·취업규칙을 확인해 정한다.
-- -----------------------------------------------------------------------------
create table if not exists public.request_types (
    code             text         primary key,
    category         text         not null check (category in (
                                    '연가', '법정·약정휴가', '특별휴가', '병가', '공가',
                                    '육아시간', '출장', '교육', '조합활동', '기타')),
    unit             text         not null check (unit in ('일', '시간')),
    allow_half_day   boolean      not null default false,
    deducts_annual   boolean      not null default false,   -- 연차 잔여에서 차감
    paid             boolean      not null default true,
    evidence         text         not null default '없음' check (evidence in ('없음', '선택', '필수')),
    evidence_hint    text,
    needs_place      boolean      not null default false,   -- 장소·목적 입력 (출장·교육)
    eligibility      text         not null default '전체' check (eligibility in ('전체', '근로시간면제자')),
    yearly_limit     numeric(5,1) check (yearly_limit is null or yearly_limit > 0),   -- 단위(일·시간) 기준 연 한도
    sort_order       integer      not null default 100,
    is_active        boolean      not null default true,
    description      text
);

-- 사용 단위 (설계서 5.2.7): 종일(allow_full_day), 반가 오전·오후(allow_half_day), 시간 단위(allow_hours)
--   time_kinds: 시간 단위 신청 때 고르는 구분 (연차: 조퇴·외출·지각). 비우면 구분 없음
--   연차 시간 단위는 1시간 단위, 1일 = 근로조건 기준표 hours_per_day(기본 8시간)로 환산해 차감
--   unit 은 기본 표시 단위이며 연 한도(yearly_limit)는 일 기준이다
alter table public.request_types add column if not exists allow_full_day boolean not null default true;
alter table public.request_types add column if not exists allow_hours    boolean not null default false;
alter table public.request_types add column if not exists time_kinds     text[];

-- 기준표 기본값 (가상 기준). 다시 실행하면 같은 값으로 맞춘다.
-- 조합활동은 기존 신청과의 연결을 위해 코드는 '조합활동' 그대로 두고 분류만 공가로 둔다.
insert into public.request_types (code, category, unit, allow_full_day, allow_half_day, allow_hours, time_kinds,
                                  deducts_annual, paid, evidence, evidence_hint, needs_place, eligibility,
                                  yearly_limit, sort_order, description)
values
  ('연차',               '연가',          '일',   true,  true,  true,  array['조퇴', '외출', '지각'],
   true,  true,  '없음', null, false, '전체', null, 10,
   '연차유급휴가. 종일·반가(오전/오후)·시간 단위(조퇴·외출·지각, 1시간 단위, 8시간=1일)'),
  ('가족돌봄휴가',       '법정·약정휴가', '일',   true,  false, false, null,
   false, false, '선택', '가족관계 확인 서류(가상 기준)', false, '전체', 10, 20, '가족 돌봄 (연 한도는 가상 기준)'),
  ('경조사휴가',         '특별휴가',      '일',   true,  false, false, null,
   false, true,  '필수', '청첩장·부고 등 확인 서류', false, '전체', null, 30, '경조사별 일수는 기관 기준표에 따름'),
  ('병가(유급)',         '병가',          '일',   true,  true,  false, null,
   false, true,  '선택', '기관 기준일수 초과 시 진단서. 병명 등 건강정보는 사유에 적지 마세요',
   false, '전체', 30, 40, '연 한도는 가상 기준'),
  ('병가(무급)',         '병가',          '일',   true,  false, false, null,
   false, false, '필수', '진단서 (건강정보는 증빙 파일로만, 사유에 적지 마세요)', false, '전체', 30, 41,
   '유급 병가 소진 후 (가상 기준)'),
  ('공가(건강검진)',     '공가',          '일',   true,  true,  true,  null,
   false, true,  '선택', '검진 확인서', false, '전체', null, 50, '법정 건강검진. 종일·반가(오전/오후)·시간'),
  ('조합활동',           '공가',          '시간', true,  false, true,  null,
   false, true,  '선택', '활동 계획', true, '근로시간면제자', null, 51,
   '공가(조합활동). 근로시간면제자로 지정된 기간에만 신청 가능'),
  ('공가(예비군·민방위)', '공가',         '일',   true,  false, true,  null,
   false, true,  '필수', '소집 통지서', false, '전체', null, 52, '훈련·소집. 종일·시간'),
  ('공가(선거·투표 등)', '공가',          '일',   true,  true,  true,  null,
   false, true,  '선택', '투표 확인증 등', false, '전체', null, 53, '선거·투표 등 공민권 행사'),
  ('육아시간',           '육아시간',      '시간', false, false, true,  null,
   false, true,  '선택', '자녀 연령 확인 서류(가상 기준)', false, '전체', null, 60, '1일 2시간 이내 (가상 기준)'),
  ('출장',               '출장',          '일',   true,  true,  true,  null,
   false, true,  '선택', '출장 공문·일정표', true, '전체', null, 70, '장소·목적 입력. 종일·반일·시간'),
  ('교육',               '교육',          '일',   true,  true,  true,  null,
   false, true,  '선택', '교육 안내문·이수증', true, '전체', null, 80,
   '장소·목적 입력. 종일·반일·시간. 승인되면 교육 이력에 표시'),
  ('기타',               '기타',          '일',   true,  true,  false, null,
   false, true,  '선택', null, false, '전체', null, 99, '기타 복무 관련 신청')
on conflict (code) do update set
  category = excluded.category, unit = excluded.unit, allow_full_day = excluded.allow_full_day,
  allow_half_day = excluded.allow_half_day, allow_hours = excluded.allow_hours, time_kinds = excluded.time_kinds,
  deducts_annual = excluded.deducts_annual, paid = excluded.paid, evidence = excluded.evidence,
  evidence_hint = excluded.evidence_hint, needs_place = excluded.needs_place,
  eligibility = excluded.eligibility, yearly_limit = excluded.yearly_limit,
  sort_order = excluded.sort_order, description = excluded.description;

-- 신청 테이블 확장 (기존 DB 에도 적용되도록 add column if not exists)
--   신청일 = created_at, 실제 사용일 = start_date~end_date (+ 시간 단위는 start_time~end_time)
alter table public.leave_requests add column if not exists request_type        text not null default '연차';
alter table public.leave_requests add column if not exists timing              text not null default '사전';
alter table public.leave_requests add column if not exists late_reason         text;
alter table public.leave_requests add column if not exists start_time          time;
alter table public.leave_requests add column if not exists end_time            time;
alter table public.leave_requests add column if not exists hours               numeric(4,1);
alter table public.leave_requests add column if not exists place               text;
alter table public.leave_requests add column if not exists purpose             text;
alter table public.leave_requests add column if not exists decision_reason     text;   -- 반려·취소 처리 사유
alter table public.leave_requests add column if not exists cancel_reason       text;   -- 근로자 취소·취소요청 사유
alter table public.leave_requests add column if not exists cancel_requested_at timestamptz;

-- 상태: 신청(승인대기) → 승인/반려/취소(승인 전 본인 취소)
--       승인 → 취소요청(본인) → 승인취소(관리자, 차감 복구) 또는 승인 유지
--       승인 → 승인취소(관리자 직접, 사유 필수)
--   '취소'는 승인 전 취소만 뜻한다. (이전 버전에서 승인 후 취소도 '취소'였던 행은 04_seed 가 '승인취소'로 바꾼다)
alter table public.leave_requests drop constraint if exists leave_requests_status_check;
alter table public.leave_requests add constraint leave_requests_status_check
  check (status in ('신청', '승인', '반려', '취소', '취소요청', '승인취소'));
-- 시간 단위 유형은 days 대신 hours 를 쓴다
alter table public.leave_requests drop constraint if exists leave_requests_days_check;
alter table public.leave_requests add constraint leave_requests_days_check check (days >= 0);
do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'leave_requests_type_fk') then
    alter table public.leave_requests add constraint leave_requests_type_fk
      foreign key (request_type) references public.request_types (code);
  end if;
  if not exists (select 1 from pg_constraint where conname = 'leave_requests_extra_chk') then
    alter table public.leave_requests add constraint leave_requests_extra_chk check (
          timing in ('사전', '사후')
      and (days > 0 or hours > 0)
      and (hours is null or hours > 0)
      and (start_time is null) = (end_time is null)
      and (end_time is null or end_time > start_time)
      and (late_reason     is null or char_length(late_reason)     <= 200)
      and (place           is null or char_length(place)           <= 100)
      and (purpose         is null or char_length(purpose)         <= 200)
      and (decision_reason is null or char_length(decision_reason) <= 200)
      and (cancel_reason   is null or char_length(cancel_reason)   <= 200)
    );
  end if;
end $$;
create index if not exists leave_requests_type_idx on public.leave_requests (request_type, start_date);

-- 시간 단위 연차(1시간 = 1/8일)를 담도록 일수 정밀도를 넓힌다 (0.125일 단위)
alter table public.leave_requests     alter column days type numeric(6,3);
-- 시간 단위 신청의 구분 (연차: 조퇴·외출·지각). 허용 값은 request_types.time_kinds 로 검사
alter table public.leave_requests add column if not exists time_kind text;
do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'leave_requests_time_kind_chk') then
    alter table public.leave_requests add constraint leave_requests_time_kind_chk
      check (time_kind is null or (char_length(time_kind) <= 10 and hours > 0));
  end if;
end $$;


-- -----------------------------------------------------------------------------
-- 3-2. 증명서 발급 신청 (재직증명서·경력증명서, 설계서 5.2.8)
--   근로자 본인 신청 → 관할 '인사복무' 관리자 발급(발급번호 자동) 또는 반려(사유 필수)
--   증명서에는 주민등록번호를 적지 않는다 (설계서 2장 개인정보 원칙)
-- -----------------------------------------------------------------------------
create table if not exists public.certificate_requests (
    id               bigint generated always as identity primary key,
    employee_id      bigint      not null references public.employees (id),
    cert_type        text        not null check (cert_type in ('재직증명서', '경력증명서')),
    purpose          text        not null check (char_length(purpose) between 1 and 100),   -- 용도
    submit_to        text        check (char_length(submit_to) <= 100),                     -- 제출처
    copies           smallint    not null default 1 check (copies between 1 and 5),
    status           text        not null default '신청' check (status in ('신청', '발급', '반려', '취소')),
    decision_reason  text        check (char_length(decision_reason) <= 200),
    issue_no         text        unique,
    issued_by        uuid        references auth.users (id) on delete set null,
    issued_at        timestamptz,
    created_at       timestamptz not null default now(),
    updated_at       timestamptz not null default now(),
    constraint certificate_requests_issue_chk check ((status = '발급') = (issue_no is not null))
);
create index if not exists certificate_requests_employee_idx on public.certificate_requests (employee_id, created_at);

-- 처리 이력: 신청·승인·반려·취소·취소요청·승인취소 때마다 1행 (03_functions 트리거가 적재)
--   처리자·처리일시·처리 사유를 남긴다. 수정·삭제 불가 (트리거로 차단)
create table if not exists public.request_history (
    id           bigint generated always as identity primary key,
    request_id   bigint      not null references public.leave_requests (id),
    from_status  text,
    to_status    text        not null,
    actor_id     uuid,
    actor_kind   text        not null check (actor_kind in ('근로자', '관리자', '시스템')),
    reason       text,
    at           timestamptz not null default now()
);
create index if not exists request_history_request_idx on public.request_history (request_id, at);

-- 근로시간면제자 지정 (조합활동 신청 자격). 지정 기간 안에서만 조합활동을 신청할 수 있다.
create table if not exists public.union_time_off (
    id           bigint generated always as identity primary key,
    employee_id  bigint       not null references public.employees (id),
    valid_from   date         not null,
    valid_to     date         not null,
    yearly_hours numeric(6,1) check (yearly_hours is null or yearly_hours > 0),
    memo         text         check (char_length(memo) <= 200),
    created_by   uuid         default app.app_user_id(),
    created_at   timestamptz  not null default now(),
    constraint union_time_off_period_chk check (valid_to >= valid_from),
    constraint union_time_off_unique unique (employee_id, valid_from)
);

-- 연가 발생 원장 (연도·유형별)
create table if not exists public.leave_entitlements (
    id              bigint generated always as identity primary key,
    employee_id     bigint       not null references public.employees (id),
    leave_year      integer      not null check (leave_year between 2000 and 2100),
    leave_type      text         not null default '연차',
    granted_days    numeric(4,1) not null check (granted_days >= 0),
    grant_date      date         not null,
    effective_from  date         not null,
    effective_to    date,
    rule_version    text         not null default 'v1',
    created_by      uuid         default app.app_user_id(),
    created_at      timestamptz  not null default now(),
    constraint leave_entitlements_unique unique (employee_id, leave_year, leave_type),
    constraint leave_entitlements_period_chk check (effective_to is null or effective_to >= effective_from)
);

-- 연가 거래 이력 (추가만). 잔여일수 = days 합계.
-- days 부호: 발생·이월·취소(+), 사용·소멸(−), 정정(±)
create table if not exists public.leave_transactions (
    id                bigint generated always as identity primary key,
    employee_id       bigint       not null references public.employees (id),
    leave_year        integer      not null check (leave_year between 2000 and 2100),
    transaction_type  text         not null check (transaction_type in ('발생', '사용', '취소', '이월', '소멸', '정정')),
    days              numeric(5,1) not null,
    transaction_date  date         not null default current_date,
    source_id         bigint,                    -- 발생: leave_entitlements.id / 사용·취소: leave_requests.id
    reason_code       text,
    created_by        uuid         default app.app_user_id(),
    created_at        timestamptz  not null default now(),
    constraint leave_transactions_sign_chk check (
        (transaction_type in ('발생', '이월', '취소') and days > 0) or
        (transaction_type in ('사용', '소멸') and days < 0) or
        (transaction_type = '정정' and days <> 0)
    ),
    constraint leave_transactions_reason_chk check (
        transaction_type not in ('정정', '이월', '소멸') or reason_code is not null
    )
);
create index if not exists leave_transactions_employee_idx on public.leave_transactions (employee_id, leave_year);
-- 시간 단위 연차(1시간 = 1/8일)를 담도록 0.125일 단위까지 (기존 DB 에도 적용)
alter table public.leave_transactions alter column days type numeric(6,3);
create unique index if not exists leave_transactions_source_uidx
    on public.leave_transactions (transaction_type, source_id) where source_id is not null;

-- 연가 사용촉진 (근로기준법 제61조, 설계서 5.2.2)
create table if not exists public.leave_promotion (
    id                 bigint generated always as identity primary key,
    employee_id        bigint       not null references public.employees (id),
    leave_year         integer      not null check (leave_year between 2000 and 2100),
    promotion_stage    smallint     not null check (promotion_stage in (1, 2)),
    target_days        numeric(4,1) not null check (target_days >= 0),
    notice_date        date,
    response_due_date  date,
    status             text         not null default '대상'
                                    check (status in ('대상', '통보', '회신', '지정통보', '완료')),
    evidence_file_id   text,                    -- 증빙 파일 경로(Storage)
    created_at         timestamptz  not null default now(),
    updated_at         timestamptz  not null default now(),
    constraint leave_promotion_unique unique (employee_id, leave_year, promotion_stage),
    constraint leave_promotion_due_chk check (
        response_due_date is null or notice_date is null or response_due_date >= notice_date
    )
);

-- 사용촉진 이력 (변경 불가, 추가만)
create table if not exists public.leave_promotion_history (
    id                bigint generated always as identity primary key,
    promotion_id      bigint      not null references public.leave_promotion (id),
    action_type       text        not null check (action_type in ('촉구', '회신', '지정통보', '증빙등록', '조회')),
    actor_id          uuid        default app.app_user_id(),
    action_at         timestamptz not null default now(),
    document_version  integer     not null default 1 check (document_version >= 1),
    evidence_file_id  text,
    details           jsonb       not null default '{}'::jsonb
);
create index if not exists leave_promotion_history_promo_idx on public.leave_promotion_history (promotion_id);

-- 연가보상 기준 (기관·직종·적용기간별, 설계서 5.2.3). org_id/job_type 이 null 이면 전체.
create table if not exists public.leave_compensation_rules (
    id                   bigint generated always as identity primary key,
    org_id               bigint       references public.organizations (id),
    job_type             text,
    effective_from       date         not null,
    effective_to         date,
    eligible_leave_type  text         not null default '연차',
    max_days             numeric(4,1) check (max_days >= 0),
    carryover_rule       text,
    exclusion_rule       text,
    rate_formula         text         not null,     -- 1일 보상단가 산식 설명
    rate_base_date       text,                      -- 단가 산정 기준일 설명
    created_at           timestamptz  not null default now(),
    updated_at           timestamptz  not null default now(),
    constraint leave_compensation_rules_period_chk check (effective_to is null or effective_to >= effective_from)
);

-- 개인별 연가보상 산정 (잔여 연가와 별도 관리)
create table if not exists public.leave_compensation (
    id                bigint generated always as identity primary key,
    employee_id       bigint        not null references public.employees (id),
    leave_year        integer       not null check (leave_year between 2000 and 2100),
    rule_id           bigint        references public.leave_compensation_rules (id),
    remaining_days    numeric(5,1)  not null check (remaining_days >= 0),
    eligible_days     numeric(5,1)  not null check (eligible_days >= 0),
    daily_rate        numeric(12,0) check (daily_rate >= 0),
    estimated_amount  numeric(14,0) check (estimated_amount >= 0),
    confirmed_amount  numeric(14,0) check (confirmed_amount >= 0),
    status            text          not null default '예상'
                                    check (status in ('예상', '검토', '확정', '지급자료전달', '지급완료')),
    reviewed_by       uuid          references auth.users (id) on delete set null,
    confirmed_by      uuid          references auth.users (id) on delete set null,
    confirmed_at      timestamptz,
    created_at        timestamptz   not null default now(),
    updated_at        timestamptz   not null default now(),
    constraint leave_compensation_unique unique (employee_id, leave_year),
    constraint leave_compensation_eligible_chk check (eligible_days <= remaining_days),
    constraint leave_compensation_confirm_chk check (
        status in ('예상', '검토') or confirmed_amount is not null
    )
);

-- 실제 지급내역 (추가만. 정정·환수·추가지급은 새 행)
create table if not exists public.leave_compensation_payments (
    id                 bigint generated always as identity primary key,
    compensation_id    bigint        not null references public.leave_compensation (id),
    paid_amount        numeric(14,0) not null,
    paid_at            date          not null,
    payment_status     text          not null default '지급'
                                     check (payment_status in ('지급', '정정', '환수', '추가지급')),
    payroll_reference  text,
    registered_by      uuid          default app.app_user_id(),
    created_at         timestamptz   not null default now()
);
create index if not exists leave_compensation_payments_comp_idx on public.leave_compensation_payments (compensation_id);

-- 근무표 (선택 기능)
create table if not exists public.shifts (
    employee_id  bigint      not null references public.employees (id),
    date         date        not null,
    shift_type   text        not null check (shift_type in ('주간', '야간', '당직', '휴무')),
    updated_at   timestamptz not null default now(),
    primary key (employee_id, date)
);

-- 출퇴근 기록 (선택 기능). 위치·생체정보는 저장하지 않는다. 누가·언제·어떤 방식만 기록.
create table if not exists public.attendance_records (
    id           bigint generated always as identity primary key,
    employee_id  bigint      not null references public.employees (id),
    at           timestamptz not null default now(),
    kind         text        not null check (kind in ('출근', '퇴근')),
    auth_method  text        not null check (auth_method in ('QR', '지문단말', '수기수정')),
    org_id       bigint      not null references public.organizations (id),
    created_at   timestamptz not null default now()
);
create index if not exists attendance_records_employee_idx on public.attendance_records (employee_id, at);


-- -----------------------------------------------------------------------------
-- 4. 공고 (설계서 5.3)
-- -----------------------------------------------------------------------------

create table if not exists public.notices (
    id            bigint generated always as identity primary key,
    type          text        not null check (type in ('일반', '안전', '산안위', '노사협의회', '전체')),
    title         text        not null check (char_length(title) between 1 and 200),
    body          text        not null default '',
    link_url      text        check (link_url is null or link_url ~ '^https://'),   -- https 만 허용
    is_global     boolean     not null default false,
    pinned        boolean     not null default false,
    start_at      timestamptz not null default now(),
    end_at        timestamptz,
    author_id     uuid        default app.app_user_id() references auth.users (id) on delete set null,
    display_name  text        not null,                                             -- 게시 명의
    result_text   text,                                                             -- 결과 이어쓰기
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now(),
    constraint notices_global_chk check ((type = '전체') = is_global),
    constraint notices_period_chk check (end_at is null or end_at > start_at)
);
create index if not exists notices_start_idx on public.notices (start_at desc);

-- 공고 대상 기관
create table if not exists public.notice_targets (
    notice_id  bigint not null references public.notices (id) on delete cascade,
    org_id     bigint not null references public.organizations (id),
    primary key (notice_id, org_id)
);
create index if not exists notice_targets_org_idx on public.notice_targets (org_id);

-- 공고 확인 기록 (집계는 관리자만)
create table if not exists public.notice_reads (
    notice_id  bigint      not null references public.notices (id) on delete cascade,
    user_id    uuid        not null references auth.users (id) on delete cascade,
    read_at    timestamptz not null default now(),
    primary key (notice_id, user_id)
);


-- -----------------------------------------------------------------------------
-- 5. 커뮤니티 (설계서 6.2)
-- -----------------------------------------------------------------------------

create table if not exists public.communities (
    id            bigint generated always as identity primary key,
    name          text        not null unique check (char_length(name) between 1 and 50),
    description   text,
    is_private    boolean     not null default false,
    scope_org_id  bigint      references public.organizations (id),   -- 공개 범위. null 이면 전체
    owner_id      uuid        not null default app.app_user_id() references auth.users (id),
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now()
);

-- 회원 (노조 커뮤니티라면 민감정보: 본인과 운영자만 조회)
create table if not exists public.community_members (
    community_id  bigint      not null references public.communities (id) on delete cascade,
    user_id       uuid        not null references auth.users (id) on delete cascade,
    role          text        not null default '회원' check (role in ('운영자', '회원')),
    status        text        not null default '신청' check (status in ('신청', '승인')),
    joined_at     timestamptz not null default now(),
    updated_at    timestamptz not null default now(),
    primary key (community_id, user_id)
);
create index if not exists community_members_user_idx on public.community_members (user_id);

create table if not exists public.community_posts (
    id            bigint generated always as identity primary key,
    community_id  bigint      not null references public.communities (id) on delete cascade,
    author_id     uuid        not null default app.app_user_id() references auth.users (id),
    title         text        not null check (char_length(title) between 1 and 200),
    body          text        not null default '',
    link_url      text        check (link_url is null or link_url ~ '^https://'),
    pinned        boolean     not null default false,
    hidden        boolean     not null default false,    -- 삭제 대신 숨김
    report_count  integer     not null default 0 check (report_count >= 0),
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now()
);
create index if not exists community_posts_community_idx on public.community_posts (community_id, created_at desc);

-- 게시글 신고 (1인 1회). 신고자는 본인만 조회.
create table if not exists public.community_post_reports (
    post_id      bigint      not null references public.community_posts (id) on delete cascade,
    user_id      uuid        not null references auth.users (id) on delete cascade,
    reported_at  timestamptz not null default now(),
    primary key (post_id, user_id)
);


-- -----------------------------------------------------------------------------
-- 6. 안전교육 (설계서 5.4 선택 기능)
-- -----------------------------------------------------------------------------

-- org_id 가 null 이면 전체 기관 대상, 아니면 해당 기관과 하위 기관 대상
create table if not exists public.safety_trainings (
    id           bigint generated always as identity primary key,
    org_id       bigint      references public.organizations (id),
    title        text        not null check (char_length(title) between 1 and 200),
    description  text        not null default '',
    link_url     text        check (link_url is null or link_url ~ '^https://'),
    start_date   date        not null,
    due_date     date        not null,
    created_by   uuid        default app.app_user_id() references auth.users (id) on delete set null,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now(),
    constraint safety_trainings_period_chk check (due_date >= start_date)
);

create table if not exists public.safety_training_completions (
    training_id   bigint      not null references public.safety_trainings (id) on delete cascade,
    employee_id   bigint      not null references public.employees (id),
    completed_at  timestamptz not null default now(),
    confirmed_by  uuid        references auth.users (id) on delete set null,
    primary key (training_id, employee_id)
);


-- -----------------------------------------------------------------------------
-- 7. 로그기록 (설계서 7.5). 추가만 가능. 수정·삭제는 03_functions 의 트리거가 막는다.
-- actor_id 는 FK를 두지 않아 계정이 지워져도 기록이 남는다.
-- -----------------------------------------------------------------------------

create table if not exists public.audit_log (
    id           bigint generated always as identity primary key,
    at           timestamptz not null default now(),
    actor_id     uuid,
    action       text        not null,
    target_type  text,
    target_id    text,
    detail       jsonb       not null default '{}'::jsonb
);
create index if not exists audit_log_at_idx    on public.audit_log (at desc);
create index if not exists audit_log_actor_idx on public.audit_log (actor_id);
