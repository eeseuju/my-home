-- 글로브마다 연결한 외부 서비스. 값은 암호화해서만 둔다
create table connections (
    workspace_id uuid not null references workspaces (id),
    service text not null
        check (service in ('google_calendar', 'google_sheet', 'todoist', 'discord')),
    secret text not null, -- Fernet으로 암호화한 값. 키는 .env의 CONNECTION_ENCRYPTION_KEY
    created_at timestamptz not null default now(),
    primary key (workspace_id, service)
);
