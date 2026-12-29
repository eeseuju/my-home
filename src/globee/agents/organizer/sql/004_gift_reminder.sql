-- 선물을 정하지 않은 일정을 잊지 않게, 멈춘 단계와 다시 알릴 날을 적는다.
alter table organizer_plans drop constraint organizer_plans_status_check;
alter table organizer_plans add constraint organizer_plans_status_check check (
    status in (
        'deciding', -- 선물을 준비할지 아직 정하지 않았다
        'asking', 'recommending', 'timing', 'preparing', 'handed', 'stopped'
    )
);
alter table organizer_plans
    add column remind_on date, -- 이날 아침에 다시 묻는다. 선물만 쓴다
    add column snoozed boolean not null default false, -- '다음에 알림 받기'를 눌렀다
    -- 지금 종류와 예산으로 처음 추천한 회차. 웹 검색 횟수를 여기부터 센다
    add column terms_round int not null default 1 check (terms_round >= 1);
