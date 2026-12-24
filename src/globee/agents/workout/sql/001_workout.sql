-- wger 운동 사전. seed_exercises.py가 미리 채우고, 실행 중에는 읽기만 한다.
create table workout_exercises (
    exercise_id int primary key, -- wger ID. 우리가 만들지 않는다
    name_en text not null,
    aliases_ko text[] not null default '{}', -- 한국어 줄임말. 예: {벤치,벤치프레스}
    category text not null check (category in ('상체', '하체', '유산소', '코어'))
);

-- 사용자가 적은 운동 기록. 원문은 이 테이블에만 둔다.
create table workout_logs (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    input_key text not null, -- 같은 저장 요청이면 같은 값. 저장 버튼을 두 번 눌러도 하나만 생긴다
    category text not null check (category in ('상체', '하체', '유산소', '코어')), -- 사용자가 누른 부위 버튼
    raw_text text not null, -- 예: 벤치 5x5 60
    done_on date not null, -- 운동한 날 (서울 날짜)
    parse_status text not null default 'pending'
        check (parse_status in ('pending', 'ok', 'needs_review')),
    created_at timestamptz not null default now(), -- 기록한 시각. done_on과 다를 수 있다
    unique (installation_id, input_key)
);
