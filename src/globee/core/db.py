"""Neon 연결과 테이블 만들기.

SQLAlchemy가 쿼리와 연결 풀을 맡고, 실제 통신은 psycopg가 한다.
테이블은 sql 폴더의 .sql 파일로 만들고, 모델(models.py)은 그 테이블을 그대로 옮겨 적는다.
"""

import atexit
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import cache
from pathlib import Path

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.types import ERROR
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy import Connection, DateTime, Engine, create_engine, make_url, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

ROOT = Path(__file__).parents[1]  # src/globee


class Base(DeclarativeBase):
    """모든 모델의 부모. 에이전트 모델도 이것을 쓴다."""

    # 시각은 모두 timestamptz로 저장한다
    type_annotation_map = {datetime: DateTime(timezone=True)}


@cache
def engine() -> Engine:
    # DATABASE_URL은 postgresql://로 적어도 된다. 드라이버는 항상 psycopg 3이다
    url = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg")
    # Neon은 쉬는 연결을 끊으니 꺼내 쓰기 전에 살아 있는지 확인한다
    return create_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,  # 오류 메시지에 저장하려던 값(매물 원문)을 넣지 않는다
        # 팀이 DB 하나를 같이 써서, 프로그램 하나가 붙잡는 연결을 적게 둔다
        pool_size=2,
        max_overflow=8,
        # Supabase의 6543 포트는 문장마다 다른 연결을 줄 수 있어 준비된 문장을 못 쓴다
        connect_args={"connect_timeout": 10, "prepare_threshold": None},
    )


@cache
def _sessions() -> sessionmaker[Session]:
    # 저장한 뒤에도 읽어 둔 값을 그대로 쓴다. 다시 읽으려면 store에서 새로 조회한다
    return sessionmaker(engine(), expire_on_commit=False)


@contextmanager
def transaction() -> Iterator[Session]:
    """`with transaction() as session:`으로 쓴다. 잘 끝나면 저장하고, 오류가 나면 취소한다."""
    with _sessions().begin() as session:
        yield session


class _Saver(PostgresSaver):
    """노드의 오류 문구에는 매물 원문이나 캘린더 ID가 섞일 수 있어 종류만 저장한다."""

    def put_writes(self, config, writes, task_id, task_path=""):
        safe = [(key, type(v).__name__ if key == ERROR else v) for key, v in writes]
        super().put_writes(config, safe, task_id, task_path)


def open_checkpointer() -> PostgresSaver:
    """멈춘 지점을 DB에 두는 saver. 테이블은 `python -m globee.core.db`가 만든다."""
    pool: ConnectionPool[psycopg.Connection[DictRow]] = ConnectionPool(
        # psycopg는 SQLAlchemy식 드라이버 표시(+psycopg)를 모른다
        os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1),
        min_size=1,
        max_size=4,
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,  # engine()과 같은 까닭
            "row_factory": dict_row,
        },
        check=ConnectionPool.check_connection,  # Neon은 쉬는 연결을 끊는다
        open=True,
    )
    atexit.register(pool.close)  # 안 닫으면 끝날 때 스레드 경고가 나며 멈칫한다
    return _Saver(pool)


def migrate(conn: Connection) -> list[str]:
    """아직 적용하지 않은 .sql 파일을 번호 순서로 적용하고, 그 이름을 돌려준다."""
    conn.execute(
        text("create table if not exists schema_migrations (name text primary key)")
    )
    done = set(conn.scalars(text("select name from schema_migrations")))

    applied = []
    # 에이전트 테이블이 runs를 가리킬 수 있으니 core를 먼저 만든다
    for folder in [ROOT / "core/sql", *sorted(ROOT.glob("agents/*/sql"))]:
        for file in sorted(folder.glob("*.sql")):
            name = file.relative_to(ROOT).as_posix()
            if name in done:
                continue
            # 파일에 문장이 여럿이거나 %가 있어도 되게, 값 없이 그대로 보낸다
            conn.exec_driver_sql(
                file.read_text(encoding="utf-8"),
                execution_options={"no_parameters": True},
            )
            conn.execute(
                text("insert into schema_migrations values (:name)"), {"name": name}
            )
            applied.append(name)
    return applied


if __name__ == "__main__":
    with engine().begin() as conn:
        names = migrate(conn)
    # CREATE INDEX CONCURRENTLY가 있어 트랜잭션이 끝난 뒤에 부른다
    open_checkpointer().setup()
    print("적용:", ", ".join(names) or "새로 적용할 것 없음")
