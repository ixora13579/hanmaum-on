-- 한마음ON 01_tables 초안 (설계서 6.1 중 1단계에 필요한 핵심 테이블)
-- 나머지 테이블·02_functions·03_rls·04_seed는 2단계(DB·RLS·가상 데이터)에서 작성한다.
-- 개인정보 원칙: 주민등록번호·집 주소·계좌번호·건강 정보·위치정보·생체정보 컬럼은 만들지 않는다.

create table if not exists organizations (
    id                    bigint generated always as identity primary key,
    name                  text not null,
    level                 smallint not null check (level in (0, 1, 2)),
    parent_id             bigint references organizations (id),
    path                  text not null unique,          -- 예: HQ, HQ.A, HQ.A.A1
    has_safety_committee  boolean not null default false,
    weather_nx            integer,                        -- 기관 날씨 조회용 격자(개인 위치 아님)
    weather_ny            integer,
    air_station           text
);

create table if not exists employees (
    user_id               uuid primary key references auth.users (id),
    employee_no           text not null unique,
    name                  text not null,
    org_id                bigint not null references organizations (id),
    job_type              text not null,
    hire_date             date not null,
    status                text not null default '재직' check (status in ('재직', '퇴직')),
    retire_date           date,
    must_change_password  boolean not null default true
);

create table if not exists role_grants (
    id           bigint generated always as identity primary key,
    user_id      uuid not null references employees (user_id),
    area         text not null check (area in ('인사복무', '안전', '소통', '시스템')),
    scope_path   text not null,
    scope_mode   text not null check (scope_mode in ('self', 'subtree')),
    granted_by   uuid references employees (user_id),
    granted_at   timestamptz not null default now(),
    expires_at   timestamptz
);

create table if not exists audit_log (
    id           bigint generated always as identity primary key,
    at           timestamptz not null default now(),
    actor_id     uuid,
    action       text not null,
    target_type  text,
    target_id    text,
    detail       jsonb
);

alter table organizations enable row level security;
alter table employees     enable row level security;
alter table role_grants   enable row level security;
alter table audit_log     enable row level security;
-- 정책이 없으면 RLS가 모든 접근을 막는다. 정책은 03_rls.sql에서 추가한다.
