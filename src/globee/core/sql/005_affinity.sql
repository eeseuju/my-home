-- 친밀도. 오른 기록만 쌓고, 점수와 떨어지는 것은 볼 때 계산한다
create table affinity_events (
    id bigint generated always as identity primary key,
    installation_id uuid not null references agent_installations (id),
    reason text not null, -- 코드에 적어 둔 짧은 이름. 원문은 넣지 않는다
    points integer not null check (points > 0),
    dedup_key text not null, -- 같은 일로 두 번 오르지 않는다
    at timestamptz not null default now(),
    unique (installation_id, dedup_key)
);
