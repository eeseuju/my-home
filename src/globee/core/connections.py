"""글로브마다 어느 외부 서비스 계정을 여는지 정한다.

에이전트는 여는 함수를 인자 없이 부른다. 그래서 core가 에이전트를 부르는 동안
"지금 어느 글로브인지"를 적어 두고(in_globe), 여는 함수가 lookup으로 읽는다.
연결이 있으면 그 값, 없고 주인이면 .env, 둘 다 아니면 열지 않는다.

in_globe 밖(명령줄 시연 등)은 .env를 쓴다. 그래서 core가 에이전트를 부르는 곳은
빠짐없이 in_globe 안이어야 한다.
"""

import hashlib
import hmac
import os
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.core.crypto import fernet
from globee.core.errors import InvalidInput, LookupUnavailable, RejectedError
from globee.core.models import Connection, Workspace

Database = Callable[[], AbstractContextManager[Session]]
_current: ContextVar[tuple[Database, UUID] | None] = ContextVar("globe", default=None)


class ConnectionMissing(RejectedError, LookupUnavailable, KeyError):
    """이 글로브가 쓸 수 있는 연결이 없다. 밖에 쓴 것은 없다.

    Todoist처럼 없어도 되는 도구는 KeyError로, 조회는 LookupUnavailable로 넘어간다.
    """


class NotLinked(ConnectionMissing):
    """남의 글로브에 그 서비스를 연결한 적이 없다. 있는데 못 여는 것과는 다르다."""


# 화면에서 연결할 수 있는 서비스와 값의 모양. 모양이 다른 값으로는 요청을 보내지 않는다
SHAPES = {
    "discord": re.compile(r"https://discord\.com/api/webhooks/\d+/[\w-]+", re.ASCII),
    "todoist": re.compile(r"[\w-]{16,200}", re.ASCII),
    "google_calendar": re.compile(r"[\w.+-]{1,200}@[A-Za-z0-9.-]{1,100}", re.ASCII),
}
TODOIST_PROJECT = re.compile(r"[\w-]{1,64}", re.ASCII)


@contextmanager
def in_globe(db: Database, workspace_id: UUID) -> Iterator[None]:
    token = _current.set((db, workspace_id))
    try:
        yield
    finally:
        _current.reset(token)


def current() -> tuple[Database, UUID] | None:
    """지금 in_globe에 적힌 (DB, 글로브 ID)."""
    return _current.get()


def local_owner() -> str:
    """봇과 명령줄이 쓰는 글로브의 주인. 정하지 않으면 로그인 전 시연용 demo-user."""
    return os.environ.get("LOCAL_OWNER_ID", "").strip() or "demo-user"


def owners() -> set[str]:
    """.env의 값을 써도 되는 사람."""
    listed = os.environ.get("GLOBE_OWNER_IDS", "").split(",")
    return {local_owner(), *(one.strip() for one in listed if one.strip())}


def from_env() -> list[str]:
    """.env에 값이 있는 서비스 이름. 있는지만 보고 값은 돌려주지 않는다."""

    def has(*names: str) -> bool:
        return all(os.environ.get(name, "").strip() for name in names)

    def any_of(prefix: str) -> bool:
        return any(has(name) for name in os.environ if name.startswith(prefix))

    found = {
        "google_calendar": has("GOOGLE_SERVICE_ACCOUNT_FILE", "GOOGLE_CALENDAR_ID"),
        "todoist": has("TODOIST_TOKEN"),
        "discord": any_of("DISCORD_WEBHOOK_")
        or (has("DISCORD_BOT_TOKEN") and any_of("DISCORD_CHANNEL_ID")),
    }
    return [service for service, ok in found.items() if ok]


def lookup(service: str) -> str | None:
    """연결한 값. None이면 .env를 써도 된다. 둘 다 안 되면 ConnectionMissing."""
    current = _current.get()
    if current is None:
        return None
    db, workspace_id = current
    with db() as session:
        row = session.get(Connection, (workspace_id, service), populate_existing=True)
        secret = row.secret if row else None
        globe = session.get(Workspace, workspace_id)
        owner = globe.owner_user_id if globe else None
    if secret is None:
        if owner in owners():
            return None
        raise NotLinked(f"{service} 연결이 없어요")
    try:
        return _fernet().decrypt(secret.encode()).decode()
    except InvalidToken:
        raise ConnectionMissing(f"{service} 연결을 열 수 없어요") from None


def proof_code(workspace_id: UUID) -> str:
    """캘린더가 내 것임을 보이려고 일정 제목에 적는 글. 글로브마다 다르고 서버만 만든다."""
    _fernet()  # 키가 없거나 틀리면 만들지 않는다
    key = os.environ["CONNECTION_ENCRYPTION_KEY"].encode()
    mark = hmac.new(key, f"calendar:{workspace_id}".encode(), hashlib.sha256)
    return f"globee-{mark.hexdigest()[:16]}"


def not_linked(service: str) -> bool:
    """지금 글로브에 그 서비스를 연결한 적이 없는지. 연결했는데 못 여는 것은 아니다."""
    try:
        lookup(service)
    except NotLinked:
        return True
    except ConnectionMissing:
        return False
    return False


def save(session: Session, workspace_id: UUID, service: str, value: str) -> None:
    """연결을 암호화해 넣거나 바꾼다. 누구의 글로브인지는 부르는 쪽이 확인한다."""
    if not value.strip():  # 빈 값은 adapters가 '연결 없음'으로 보고 주인의 .env를 쓴다
        raise InvalidInput("연결할 값이 비어 있어요")
    secret = _fernet().encrypt(value.encode()).decode()
    session.execute(
        insert(Connection)
        .values(workspace_id=workspace_id, service=service, secret=secret)
        .on_conflict_do_update(
            index_elements=["workspace_id", "service"], set_={"secret": secret}
        )
    )


def linked(session: Session, workspace_id: UUID) -> list[str]:
    """연결해 둔 서비스 이름. 값은 읽지 않는다."""
    query = select(Connection.service).where(Connection.workspace_id == workspace_id)
    return sorted(session.scalars(query))


def remove(session: Session, workspace_id: UUID, service: str) -> None:
    session.execute(
        delete(Connection).where(
            Connection.workspace_id == workspace_id, Connection.service == service
        )
    )


def _fernet() -> Fernet:
    return fernet(
        os.environ.get("CONNECTION_ENCRYPTION_KEY", ""),
        ConnectionMissing("연결 암호화 키가 없거나 틀려요"),
    )


# 승인 카드의 '할 일' 중 Discord에 올리는 줄. 요정의 문구는 이 말로 시작해야 한다
_DISCORD_LINE = re.compile(r"(discord|디스코드)\b", re.IGNORECASE)
_CALENDAR_LINE = re.compile(r"(Google Calendar|구글 캘린더|캘린더)(?=\b)")


def fit_card(card: dict) -> dict:
    """연결하지 않은 서비스에 맞춰 승인 카드의 문구를 고친다."""
    if not_linked("discord"):  # 건너뛸 일은 한다고 적지 않는다
        planned = [x for x in card["planned"] if not _DISCORD_LINE.match(x)]
        card = {**card, "planned": planned}
    # 할 일 제목은 직접 하도록 그대로 보여 주고, 만들지 않는다고만 알린다
    if any(x.startswith("할 일:") for x in card["planned"]) and not_linked("todoist"):
        note = "Todoist 연결이 없어 할 일은 앱에 저장해요"
        card = {**card, "summary": [*card["summary"], note]}
    if any(_CALENDAR_LINE.match(x) for x in card["planned"]) and not_linked(
        "google_calendar"
    ):
        planned = [_CALENDAR_LINE.sub("앱 달력", x) for x in card["planned"]]
        summary = [*card["summary"], "캘린더 연결이 없어 앱에 저장해요"]
        card = {**card, "planned": planned, "summary": summary}
    return card


def kept_in_app(actions: Iterable[str]) -> bool:
    """만든 것 중 일정이 있고, 구글이 아니라 앱에 넣었는지."""
    has_event = any(name.startswith("calendar.") for name in actions)
    return has_event and not_linked("google_calendar")
