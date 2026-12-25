-- 영수증 사진이나 직접 적은 글. 사진은 읽고 나면 바로 지우고, 늦어도 7일 뒤에 지운다.
create table fridge_receipts (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    input_key text not null, -- 사진이나 글의 지문. 같은 영수증을 두 번 넣지 않는다
    raw_text text,
    image bytea,
    image_type text,
    created_at timestamptz not null default now(),
    unique (installation_id, input_key)
);

-- 재고. 재료 이름마다 한 줄이다.
create table fridge_items (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    name text not null, -- 표준 이름 (대파, 계란)
    category text not null default '',
    tracking text not null check (tracking in ('count', 'approximate', 'pantry')),
    quantity double precision check (quantity >= 0), -- count에서만 쓴다. 모르면 비운다
    unit text not null default '',
    level text not null default 'unsure'
        check (level in ('enough', 'low', 'finished', 'unsure')),
    checked_at timestamptz, -- 사람이 마지막으로 확인하거나 산 시각
    updated_at timestamptz not null default now(),
    unique (installation_id, name)
);

-- Muse가 구글시트에 모아 준 레시피
create table fridge_recipes (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    sheet_key text not null,
    title text not null,
    steps text not null default '',
    source_url text not null default '',
    complete boolean not null, -- 재료를 읽지 못했으면 거짓. 추천하지 않는다
    synced_at timestamptz not null default now(),
    unique (installation_id, sheet_key)
);

create table fridge_recipe_ingredients (
    recipe_id uuid not null references fridge_recipes (id),
    name text not null,
    quantity double precision,
    unit text not null default '',
    primary key (recipe_id, name)
);

-- 저녁 한 끼. 답을 모으는 동안 status가 앞으로 나아간다.
create table fridge_meals (
    id uuid primary key default gen_random_uuid(),
    installation_id uuid not null references agent_installations (id),
    meal_key text not null, -- <날짜>#<그날 몇 번째>
    visits_mart boolean, -- 답하기 전에는 비어 있다
    status text not null check (
        status in ('asking', 'checking', 'choosing', 'shopping', 'ready', 'cooked', 'stopped')
    ),
    ask_names text[] not null default '{}', -- 충분한지 물어볼 재료
    round int not null default 1 check (round >= 1),
    shown uuid[] not null default '{}', -- 이미 보여 준 레시피
    recipe_id uuid references fridge_recipes (id),
    created_at timestamptz not null default now(),
    unique (installation_id, meal_key)
);

create table fridge_shopping_items (
    meal_id uuid not null references fridge_meals (id),
    name text not null,
    quantity double precision,
    unit text not null default '',
    status text not null default 'planned' check (status in ('planned', 'bought', 'excluded')),
    bought_at timestamptz, -- 이 뒤에 온 영수증에서 같은 재료를 또 넣지 않는다
    primary key (meal_id, name)
);

-- 요리에 쓴 재료. 한 끼에 한 번만 뺀다.
create table fridge_usages (
    meal_id uuid not null references fridge_meals (id),
    name text not null,
    quantity double precision, -- 뺀 양. 대략 재는 재료면 비운다
    used_up boolean not null default false,
    primary key (meal_id, name)
);
