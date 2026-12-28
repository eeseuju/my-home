-- 글로브 방문. 줄이 있는 글로브만 다른 사람이 겉모습을 보고 방명록을 남긴다. 기본은 꺼짐
create table globe_visits (
    workspace_id uuid primary key references workspaces (id)
);

create table guestbook (
    id uuid primary key default gen_random_uuid(),
    workspace_id uuid not null references workspaces (id),
    author text not null, -- 남긴 사람의 로그인 ID
    text text not null, -- 방문자가 쓴 글. 에이전트 입력, 로그, 감사로그에 쓰지 않는다
    created_at timestamptz not null default now()
);

create index on guestbook (workspace_id, created_at);
