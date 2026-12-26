-- 기존 설치의 원래 시각은 기록되지 않았으므로 마이그레이션 시각을 사용한다.
alter table agent_installations add column installed_at timestamptz not null default now();
