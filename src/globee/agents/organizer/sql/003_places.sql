-- 음식관광 DB(서울관광재단)에서 옮겨 둔 서울 식당. 메뉴 가격이 있는 곳만 담는다.
-- 공개 자료라 글로브마다 따로 두지 않는다. python -m globee.agents.organizer 로 새로 받는다.
create table organizer_places (
    id bigint primary key, -- 음식관광 DB의 식당 ID
    name text not null,
    address text not null, -- 도로명 주소. 없으면 지번 주소
    lot_address text not null default '', -- 동 이름으로 찾을 때 쓴다
    lat double precision not null,
    lon double precision not null,
    category text not null default '',
    hours text not null default '', -- 영업시간과 쉬는 날
    menus jsonb not null, -- [{"name": "칼국수", "price": 9000}]
    price_won int not null check (price_won > 0), -- 메뉴 가격의 가운데 값
    fetched_at timestamptz not null default now()
);
create index on organizer_places (lat, lon);

-- "홍대", "을지로"를 좌표로 바꿀 때 쓰는 역과 명소.
create table organizer_landmarks (
    name text primary key,
    lat double precision not null,
    lon double precision not null
);
