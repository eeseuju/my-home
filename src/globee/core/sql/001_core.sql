-- 공통 테이블. 한 번 적용한 파일은 고치지 않고, 바꿀 것은 002_...sql로 새로 만든다.

create table workspaces (
    id uuid primary key default gen_random_uuid(),
    owner_user_id text not null, -- Keycloak 사용자 ID
    name text not null
);

create table agent_installations (
    id uuid primary key default gen_random_uuid(),
    workspace_id uuid not null references workspaces (id),
    agent text not null, -- "dog"
    config jsonb not null default '{}', -- 키나 토큰은 넣지 않는다
    enabled boolean not null default true,
    unique (workspace_id, agent)
);

create table runs (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    business_key text not null, -- 무엇이 같은 일인지
    attempt integer not null default 1 check (attempt >= 1),
    status text not null, -- states.py의 RunStatus
    external_ids jsonb not null default '{}',
    errors jsonb not null default '[]',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (installation_id, business_key, attempt) -- 같은 일을 두 번 하지 않는다
);

create table approvals (
    run_id uuid primary key references runs (id),
    decision text check (decision in ('approved', 'rejected', 'expired')), -- 비어 있으면 대기 중
    choice text,
    decided_by text,
    reason text,
    expires_at timestamptz not null,
    decided_at timestamptz
);

create table outbox (
    id uuid primary key default gen_random_uuid(),
    run_id uuid not null references runs (id),
    kind text not null, -- "approval_request", "result"
    payload jsonb not null,
    status text not null default 'pending' check (status in ('pending', 'sent', 'failed')),
    tries integer not null default 0,
    unique (run_id, kind) -- 같은 알림을 두 번 보내지 않는다
);

create table audit (
    id bigint generated always as identity primary key,
    run_id uuid not null references runs (id),
    at timestamptz not null default now(),
    node text,
    event text not null,
    from_status text,
    to_status text,
    actor text not null,
    detail jsonb not null default '{}' -- 비밀값과 원문은 가리고 넣는다
);

create index on audit (run_id);