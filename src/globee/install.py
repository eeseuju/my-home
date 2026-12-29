"""요정들을 시연용 글로브에 설치한다. 여러 번 실행해도 하나만 생긴다.

실행: uv run --env-file .env python -m globee.install
"""

import os
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert

from globee.adapters.google_login import logged_in
from globee.core import store
from globee.core.connections import local_owner
from globee.core.db import transaction
from globee.core.models import AgentInstallation, Workspace

OWNER = local_owner()
FAIRIES = ("calendar", "organizer", "fridge")
FIRST_GLOBE = ("calendar",)  # 첫 로그인 글로브. 나머지는 사용자가 직접 부른다


def bot_agents() -> tuple[str, ...]:
    """봇 글로브를 고르는 기준. 봇을 안 쓰면 비어 있다.

    봇은 고른 글로브에 설치된 에이전트를 모두 맡는다.
    """
    # .env.example의 예시 글자를 그대로 둔 것은 봇을 안 쓰는 것으로 본다
    token = os.environ.get("DISCORD_BOT_TOKEN", "")
    return () if token in ("", "your-bot-token") else FAIRIES


def starter_agents() -> tuple[str, ...]:
    """새 글로브에 까는 요정."""
    # 슬래시 명령이 쓰는 것도 넣는다. 제련소는 키가 없으면 봇이 볼 때마다 실패해 뺀다
    forge = ("forge",) if os.environ.get("FORGE_ENCRYPTION_KEY") else ()
    return (*FAIRIES, "dog", "workout", *forge)


def install(db=transaction) -> UUID:
    """글로브의 ID를 돌려준다."""
    with db() as session:
        globe = store.find_bot_globe(session, OWNER, FAIRIES)
        if globe is None:
            row = Workspace(owner_user_id=OWNER, name="시연")
            session.add(row)
            session.flush()
            globe = row.id
        # 번역은 주인의 Gmail을 읽어서 새 글로브(starter_agents)에는 깔지 않는다
        mine = ("translator",) if logged_in() else ()
        for agent in (*starter_agents(), *mine):
            session.execute(
                insert(AgentInstallation)
                .values(workspace_id=globe, agent=agent)
                .on_conflict_do_nothing(index_elements=["workspace_id", "agent"])
            )
    return globe


if __name__ == "__main__":
    print("설치한 글로브:", install())
