-- 몇 번째 시도인지. 실패한 글을 사용자가 다시 넣으면 1 늘린다.
alter table dog_listings add column attempt integer not null default 1 check (attempt >= 1);
