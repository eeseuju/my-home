-- 캘린더를 연결하지 않은 남의 글로브의 일정. 연결하면 그때부터는 구글에 넣는다(옮기지 않는다)
create table local_events (
    workspace_id uuid not null references workspaces (id),
    id text not null, -- 표식의 지문. 두 번 만들어도 하나
    title text not null,
    description text not null default '',
    starts_at timestamptz not null,
    ends_at timestamptz not null,
    all_day boolean not null default false,
    updated_by text, -- 마지막으로 고친 실행의 표식
    previous jsonb, -- 고치기 전 값. 되돌릴 때 쓴다
    created_at timestamptz not null default now(),
    primary key (workspace_id, id)
);
alter table local_events enable row level security;
