-- 번역 요정 테이블. 한 번 적용한 파일은 고치지 않고, 바꿀 것은 002_...sql로 새로 만든다.
-- 팀이 함께 쓰는 DB라 고객 주소, 제목, 파일 이름, 원문과 번역문은 넣지 않는다.
-- 그것들은 Gmail과 노트북의 작업 폴더에만 있다.

create table translator_jobs (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    mail_id text not null, -- Gmail의 메일 ID
    files jsonb not null default '[]', -- 카드에 보여 줄 종류별 개수. 이름은 적지 않는다
    links jsonb not null default '[]', -- 카드로 물은 링크의 해시. 주소는 적지 않는다
    -- found: 시작할지 물음, asking: 어느 말로 번역할지 물음, done: 확인을 기다림, closed: 끝
    status text not null check (
        status in ('ignored', 'found', 'queued', 'working', 'asking', 'failed', 'done', 'closed')
    ),
    step text not null default '', -- 지금 하는 일. /현황에 보여 준다
    targets text not null default '' check (targets in ('', 'ko', 'en', 'ko,en')),
    round integer not null default 1 check (round >= 1), -- 다시 물을 때마다 1씩 는다
    summary jsonb not null default '[]', -- 완료 카드에 보여 줄 줄
    error text not null default '',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (installation_id, mail_id)
);
