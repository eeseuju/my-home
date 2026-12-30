-- public 스키마의 모든 표에 RLS(행 보안)를 켠다. 정책은 만들지 않아서, 화면의 공개 키로
-- 들어오는 요청(anon, authenticated)은 아무 줄도 읽거나 고치지 못한다.
-- 우리 서버는 표의 주인(postgres)으로 접속하므로 영향이 없다(FORCE를 켜지 않는다).
-- 여러 번 돌려도 된다. update.sh가 SQL을 적용한 뒤 매번 실행한다.
do $$
declare
    t text;
begin
    for t in select tablename from pg_tables where schemaname = 'public' loop
        execute format('alter table public.%I enable row level security', t);
    end loop;
end
$$;
