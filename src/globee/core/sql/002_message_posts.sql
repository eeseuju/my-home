-- Discord 웹훅은 "이미 올렸나?"를 검색할 수 없어 보내기 전에 여기에 적는다. 글 내용과 웹훅 주소는 넣지 않는다.

create table message_posts (
    marker text primary key, -- 실행마다 다른 표식. 같은 표식은 한 번만 보낸다
    run_id uuid not null references runs (id),
    status text not null check (status in ('sending', 'sent')),
    message_id text, -- 보낸 뒤 채운다
    created_at timestamptz not null default now()
);
