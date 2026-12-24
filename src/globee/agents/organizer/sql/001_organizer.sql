-- Muse가 구글시트에 모아 준 관심 목록. 시트에서 읽어 여기에 옮겨 둔다.
create table organizer_interests (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    sheet_key text not null, -- 시트 줄의 지문. 같은 줄을 두 번 저장하지 않는다
    kind text not null
        check (kind in ('restaurant', 'gift', 'outing', 'home', 'unknown')),
    title text not null,
    place text not null default '',
    price_won int check (price_won >= 0), -- 모르면 비운다
    supplies text[] not null default '{}', -- 준비물
    source_url text not null default '',
    synced_at timestamptz not null default now(),
    unique (installation_id, sheet_key)
);

-- 챙겨야 할 날 하나. 답을 모으는 동안 status가 앞으로 나아간다.
create table organizer_plans (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    source_key text not null, -- event:<일정 ID>:<날짜> 또는 weekend:<토요일>
    kind text not null check (kind in ('friend', 'gift', 'weekend')),
    calendar_event_id text, -- 빈 주말이면 비운다
    event_title text not null default '',
    target_date date not null, -- 빈 주말이면 토요일
    answer text not null, -- meal, other, gift, out, home
    area text not null default '',
    category text not null default '', -- 선물 종류
    budget_won int check (budget_won >= 0),
    status text not null check (
        status in ('asking', 'recommending', 'timing', 'preparing', 'handed', 'stopped')
    ),
    round int not null default 1 check (round >= 1), -- 몇 번째 추천
    created_at timestamptz not null default now(),
    unique (installation_id, source_key)
);

-- 추천한 후보. 다시 추천할 때 이미 본 것을 뺀다.
create table organizer_candidates (
    id uuid primary key default gen_random_uuid(),
    plan_id uuid not null references organizer_plans (id),
    interest_id uuid references organizer_interests (id), -- 목록 밖의 제안이면 비운다
    round int not null,
    seq int not null, -- 보여 준 순서
    title text not null,
    place text not null default '',
    url text not null default '',
    reason text not null default '',
    supplies text[] not null default '{}',
    selected boolean not null default false,
    unique (plan_id, round, seq)
);
