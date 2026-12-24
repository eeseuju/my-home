-- 모자란 값을 묻는 매물. 글에서 처음 읽은 값에 답을 채워 가며, 다시 검사할 때 이 값을 쓴다.
create table dog_asks (
    listing_id uuid primary key references dog_listings (id) on delete cascade,
    installation_id uuid not null references agent_installations (id),
    info jsonb not null, -- 읽은 값과 답한 값. typed는 직접 입력한 칸, unknown은 모른다고 한 칸
    step integer not null default 1, -- 질문 번호. 답을 받을 때마다 늘어난다
    field text -- 지금 묻는 칸. 비어 있으면 더 묻지 않는다
);
