import os
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.orm import Session

from globee.core.db import engine, migrate
from globee.core.models import AgentInstallation, Workspace

pytest_plugins = ["tests.fairies_world"]
os.environ.setdefault("DOG_ENCRYPTION_KEY", Fernet.generate_key().decode())


@pytest.fixture
def session():
    """임시 공간(schema)에 테이블을 만들고, 끝나면 전부 취소한다."""
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL이 없음")
    with Session(engine()) as s:
        schema = f"test_{uuid4().hex}"
        s.execute(text(f"create schema {schema}"))
        s.execute(text(f"set local search_path to {schema}"))
        migrate(s.connection())
        yield s
        s.rollback()


@pytest.fixture
def install(session):
    """글로브를 만들고 에이전트를 설치하는 함수."""

    def _install(name="my-home", agent="fake"):
        globe = Workspace(owner_user_id="user-1", name=name)
        session.add(globe)
        session.flush()
        installation = AgentInstallation(workspace_id=globe.id, agent=agent)
        session.add(installation)
        session.flush()
        return installation.id

    return _install
