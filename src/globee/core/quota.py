"""주인이 아닌 사람의 하루 AI 호출 수를 센다. AI를 부르기 직전에 charge를 부른다.

어느 글로브인지는 connections.in_globe가 적어 둔 것을 읽는다. 글로브 밖(봇의 말 알아듣기,
명령줄)은 주인만 쓰는 길이라 세지 않는다.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.dialects.postgresql import insert

from globee.core import connections, settings
from globee.core.errors import InvalidInput, RejectedError
from globee.core.models import LlmUsage, Workspace

SEOUL = ZoneInfo("Asia/Seoul")


class QuotaExceeded(RejectedError, InvalidInput):
    """오늘 쓸 수 있는 AI 호출을 다 썼다. 부르지 않았다."""


def charge() -> None:
    """한 번을 세고, 상한이면 QuotaExceeded."""
    current = connections.current()
    if current is None:
        return
    db, workspace_id = current
    with db() as session:
        globe = session.get(Workspace, workspace_id)
        owner = globe.owner_user_id if globe else ""
        if owner in connections.owners():
            return
        limit = settings.value(
            session, settings.DAILY_LLM_LIMIT, settings.DEFAULT_DAILY_LLM_LIMIT
        )
        # 한 문장으로 세어 동시에 불러도 상한을 넘지 않는다
        counted = limit > 0 and session.scalar(
            insert(LlmUsage)
            .values(owner_user_id=owner, day=datetime.now(SEOUL).date(), calls=1)
            .on_conflict_do_update(
                index_elements=["owner_user_id", "day"],
                set_={"calls": LlmUsage.calls + 1},
                where=LlmUsage.calls < limit,
            )
            .returning(LlmUsage.calls)
        )
    if not counted:
        raise QuotaExceeded("오늘 AI를 쓸 수 있는 횟수를 다 썼어요")
