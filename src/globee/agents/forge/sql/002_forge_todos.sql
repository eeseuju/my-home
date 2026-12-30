-- Todoist를 연결하지 않은 남의 글로브의 할 일. 체크한 것만 7일 뒤 지운다
create table forge_todos (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    marker text not null unique, -- 실행과 순번. 두 번 만들어도 하나
    title text not null,
    due_at timestamptz,
    done_at timestamptz,
    created_at timestamptz not null default now()
);
alter table forge_todos enable row level security;
