-- 웹 화면의 메모판. 글로브 주인만 읽고 쓴다
create table memos (
    id uuid primary key default gen_random_uuid(),
    workspace_id uuid not null references workspaces (id),
    scope text not null check (scope in ('team', 'mine')), -- 팀 메모, 나의 메모
    text text not null, -- 사용자가 쓴 글. 로그와 감사로그에 남기지 않는다
    color text not null check (color in ('yel', 'pink', 'mint', 'sky')),
    created_at timestamptz not null default now()
);

create index on memos (workspace_id, scope, created_at);
