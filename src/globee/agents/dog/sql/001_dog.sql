-- 접수한 매물 글. 원문은 이 테이블에만 둔다.
create table dog_listings (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    business_key text not null, -- 글의 지문. 같은 글이면 같다
    raw_text text not null,
    visit_at timestamptz, -- 비우면 24시간 뒤에 오는 첫 토요일 11시
    created_at timestamptz not null default now(),
    unique (installation_id, business_key)
);
