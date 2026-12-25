-- Discord 봇이 올린 질문과 승인 카드. key가 유일해서 같은 것을 두 번 올리지 않는다.
create table bot_prompts (
    id uuid primary key default gen_random_uuid(), -- 버튼에 적어 두는 값
    installation_id uuid not null references agent_installations (id),
    key text not null unique, -- run:<실행 ID>, result:<실행 ID>, ask:<설치 ID>:<질문 ID>
    payload jsonb not null, -- 버튼과 글
    status text not null default 'open' check (status in ('open', 'closed')),
    posted boolean not null default false,
    created_at timestamptz not null default now()
);
