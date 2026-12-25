"""세 요정을 시연용 글로브에 설치한다. 여러 번 실행해도 하나만 생긴다.

실행: uv run --env-file .env python -m globee.install
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from globee.core.db import transaction
from globee.core.models import AgentInstallation, Workspace
from globee.demo import OWNER

FAIRIES = ("calendar", "organizer", "fridge")


def install(db=transaction) -> UUID:
    """글로브의 ID를 돌려준다."""
    with db() as session:
        globe = session.scalar(
            select(Workspace.id)
            .where(Workspace.owner_user_id == OWNER)
            .order_by(Workspace.id)
        )
        if globe is None:
            row = Workspace(owner_user_id=OWNER, name="시연")
            session.add(row)
            session.flush()
            globe = row.id
        for agent in FAIRIES:
            session.execute(
                insert(AgentInstallation)
                .values(workspace_id=globe, agent=agent)
                .on_conflict_do_nothing(index_elements=["workspace_id", "agent"])
            )
    return globe


if __name__ == "__main__":
    print("설치한 글로브:", install())
