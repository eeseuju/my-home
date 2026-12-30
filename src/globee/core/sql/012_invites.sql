-- 초대 코드. 방문과 방명록 쓰기는 이 코드로만 한다. 초기화하면 줄의 코드가 바뀐다
create table if not exists invite_codes (
    workspace_id uuid primary key references workspaces (id) on delete cascade,
    code text not null unique,
    visit_total bigint not null default 0 -- 오래된 방문 줄을 지워도 남는 총 수
);

alter table invite_codes enable row level security;

-- 글로브 방문 수. 같은 사람은 하루(서울 시간) 한 줄. 주인에게는 수만 보여 준다
create table if not exists visits (
    workspace_id uuid not null references workspaces (id) on delete cascade,
    visitor text not null, -- 방문한 사람의 로그인 ID. 밖으로 내지 않는다
    day date not null,
    primary key (workspace_id, visitor, day)
);

alter table visits enable row level security;
