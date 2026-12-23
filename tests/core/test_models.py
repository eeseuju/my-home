"""모델과 .sql 파일이 만든 테이블이 어긋나지 않았는지 확인한다.

테이블은 .sql로 만들고 모델은 손으로 옮겨 적으니, 한쪽만 고치면 여기서 걸린다.
"""

from sqlalchemy import inspect

import globee.agents  # noqa: F401  에이전트 모델도 Base에 등록한다
from globee.core.db import Base

NOT_MODELED = {"schema_migrations"}


def _columns(table) -> dict[str, bool]:
    """열 이름 -> 비워 둘 수 있는지."""
    return {column.name: column.nullable for column in table.columns}


def test_every_table_has_a_model(session):
    tables = set(inspect(session.connection()).get_table_names()) - NOT_MODELED

    assert tables == set(Base.metadata.tables)


def test_models_match_tables(session):
    db = inspect(session.connection())

    for name, table in Base.metadata.tables.items():
        real = {c["name"]: c["nullable"] for c in db.get_columns(name)}
        assert _columns(table) == real, name
