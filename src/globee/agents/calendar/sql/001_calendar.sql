-- 캘린더 요정이 받은 일정 요청. 다른 요정이 맡기거나 사용자가 직접 적는다.
create table calendar_requests (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    request_key text not null, -- 같은 요청이면 같은 값. 두 번 와도 하나만 생긴다
    source text not null, -- user, organizer, fridge
    kind text not null check (kind in ('create', 'update', 'cancel', 'text')),
    event_id text, -- update, cancel: 고칠 일정
    title text,
    starts_at timestamptz, -- update에서 비우면 시간을 그대로 둔다
    ends_at timestamptz,
    raw_text text, -- text: 사용자가 적은 글. 이 테이블에만 둔다
    note text not null default '', -- 승인 뒤 Discord 카드에 함께 적을 글
    created_at timestamptz not null default now(),
    unique (installation_id, request_key)
);
