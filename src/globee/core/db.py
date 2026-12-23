"""Neon 연결과 테이블 만들기."""

import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).parents[1]  # src/globee


def connect() -> psycopg.Connection:
    """`with connect() as conn:`으로 쓴다. 잘 끝나면 저장하고, 오류가 나면 취소한다."""
    return psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=10
    )


def migrate(conn: psycopg.Connection) -> list[str]:
    """아직 적용하지 않은 .sql 파일을 번호 순서로 적용하고, 그 이름을 돌려준다."""
    conn.execute("create table if not exists schema_migrations (name text primary key)")
    done = {row["name"] for row in conn.execute("select name from schema_migrations")}

    applied = []
    # 에이전트 테이블이 runs를 가리킬 수 있으니 core를 먼저 만든다
    for folder in [ROOT / "core/sql", *sorted(ROOT.glob("agents/*/sql"))]:
        for file in sorted(folder.glob("*.sql")):
            name = file.relative_to(ROOT).as_posix()
            if name in done:
                continue
            conn.execute(file.read_text(encoding="utf-8"))
            conn.execute("insert into schema_migrations values (%s)", [name])
            applied.append(name)
    return applied


if __name__ == "__main__":
    with connect() as conn:
        names = migrate(conn)
    print("적용:", ", ".join(names) or "새로 적용할 것 없음")
