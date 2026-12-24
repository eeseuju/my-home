-- wger 운동 사전. seed_exercises.py가 미리 채우고, 실행 중에는 읽기만 한다.
create table workout_exercises (
    exercise_id int primary key, -- wger ID. 우리가 만들지 않는다
    name_en text not null,
    aliases_ko text[] not null default '{}', -- 한국어 줄임말. 예: {벤치,벤치프레스}
    category text not null check (category in ('상체', '하체', '유산소', '코어'))
);
