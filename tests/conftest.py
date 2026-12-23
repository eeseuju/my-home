import os
from uuid import uuid4

import pytest

from globee.core.db import connect, migrate


@pytest.fixture
def conn():
    """임시 공간(schema)에 테이블을 만들고, 끝나면 전부 취소한다."""
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL이 없음")
    with connect() as c:
        schema = f"test_{uuid4().hex}"
        c.execute(f"create schema {schema}")
        c.execute(f"set local search_path to {schema}")
        migrate(c)
        yield c
        c.rollback()


@pytest.fixture
def install(conn):
    """글로브를 만들고 에이전트를 설치하는 함수."""

    def _install(name="my-home", agent="fake"):
        globe = conn.execute(
            "insert into workspaces (owner_user_id, name)"
            " values ('user-1', %s) returning id",
            [name],
        ).fetchone()
        return conn.execute(
            "insert into agent_installations (workspace_id, agent)"
            " values (%s, %s) returning id",
            [globe["id"], agent],
        ).fetchone()["id"]

    return _install
