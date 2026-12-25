-- 검사 결과. 실행 하나에 한 줄이다. 매물을 지우면 같이 지워진다.
create table dog_checks (
    run_id uuid primary key references runs (id),
    installation_id uuid not null references agent_installations (id),
    listing_id uuid not null references dog_listings (id) on delete cascade,
    grade text not null, -- 화면에서 거르는 값
    ratio double precision, -- 전세가율(%). ⚪이면 비운다
    info jsonb not null, -- 글에서 읽은 값. 번지가 있다
    verdict jsonb not null, -- 시세 근거와 범위, 또는 못 구한 이유
    checked_at timestamptz not null default now()
);
