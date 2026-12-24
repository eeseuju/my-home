-- 구·주택 유형별 한 달치 매매 실거래가. 공개 자료라 설치(글로브)를 가리지 않고 함께 쓴다.
create table dog_trade_months (
    house_type text not null,
    lawd_cd text not null, -- 시군구 코드 5자리
    ym text not null, -- 계약월 YYYYMM
    trades jsonb not null, -- 판정에 쓰는 칸만
    fetched_at timestamptz not null default now(),
    primary key (house_type, lawd_cd, ym)
);
