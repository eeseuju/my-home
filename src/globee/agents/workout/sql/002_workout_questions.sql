-- 기록에서 빠진 것(무게, 횟수 등)을 한 번만 묻는다. 기록 하나에 질문도 하나다.
create table workout_questions (
    log_id uuid primary key references workout_logs (id),
    installation_id uuid not null references agent_installations (id),
    items jsonb not null, -- LLM이 나눈 운동 목록. 원문은 넣지 않는다
    asked_on date not null, -- 물어본 날 (서울 날짜). 오래된 질문은 보여 주지 않는다
    status text not null default 'open'
        check (status in ('open', 'answered', 'skipped'))
);
