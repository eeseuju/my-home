-- 구·주택 유형별 한 달치 전월세 실거래가. dog_trade_months와 같은 모양이다. 번지는 공개 자료라 담는다.
create table dog_rent_months (
    house_type text not null,
    lawd_cd text not null,
    ym text not null,
    trades jsonb not null,
    fetched_at timestamptz not null default now(),
    primary key (house_type, lawd_cd, ym)
);
