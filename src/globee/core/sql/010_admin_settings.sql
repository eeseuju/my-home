-- 관리자가 바꾼 설정. 줄을 지우지 않아 누가 언제 바꿨는지 남고, 가장 새 줄이 지금 값이다
create table setting_changes (
    id bigint generated always as identity primary key,
    name text not null,
    value jsonb not null,
    changed_by text not null, -- 관리자의 로그인 ID
    changed_at timestamptz not null default now()
);

create index on setting_changes (name, id);

-- 주인이 아닌 사람이 하루에 부른 AI 횟수. 날짜는 한국 시간
create table llm_usage (
    owner_user_id text not null,
    day date not null,
    calls integer not null,
    primary key (owner_user_id, day)
);
