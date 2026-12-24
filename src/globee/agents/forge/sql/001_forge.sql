-- 멘탈리티제련소 테이블. 한 번 적용한 파일은 고치지 않고, 바꿀 것은 002_...sql로 새로 만든다.

create table forge_submissions (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    input_key text not null, -- 비밀키를 섞은 글의 지문. 같은 글이면 같다
    key_id text not null, -- 어느 키로 잠갔는지. 키가 다르면 건드리지 않는다
    raw_text_enc bytea, -- 암호화한 원문. 정리를 저장하면서 비운다
    attempt integer not null default 1 check (attempt >= 1),
    created_at timestamptz not null default now(),
    received boolean not null default false, -- 다른 글로브에서 넘겨받은 글. 다시 넘기자고 안 한다
    unique (installation_id, input_key)
);

create table forge_reports (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    submission_id uuid not null unique references forge_submissions (id),
    key_id text not null,
    body_enc bytea, -- 암호화한 분류와 정리. 안전 중단이면 비어 있다
    excuse_chars integer not null check (excuse_chars >= 0),
    counted_chars integer not null check (counted_chars >= 0),
    safety_stop boolean not null,
    kept boolean not null default false, -- 일기로 보관
    tags_enc bytea,
    created_at timestamptz not null default now(),
    delete_after timestamptz, -- 보관하면 비운다
    move_target uuid references workspaces (id) on delete set null, -- 넘길 글로브
    -- asked: 답을 기다림, moving: 넘기는 중, moved: 넘김, stayed: 여기서 계속
    move_state text check (move_state in ('asked', 'moving', 'moved', 'stayed')),
    move_at timestamptz -- move_state를 마지막으로 바꾼 시각
);
