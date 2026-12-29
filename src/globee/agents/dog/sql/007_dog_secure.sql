-- 원문은 암호화해서만 새로 넣고 7일 뒤 지운다. 이 파일 전의 원문(raw_text)은 그대로 둔다.
alter table dog_listings alter column raw_text drop not null;
alter table dog_listings add column raw_text_enc bytea;
alter table dog_listings add column key_id text;
alter table dog_listings add column raw_saved_at timestamptz not null default now();
