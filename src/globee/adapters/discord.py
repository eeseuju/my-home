"""Discord에 글 올리기, 조회, 삭제. 봇 토큰이 있으면 봇이, 없으면 웹훅이 한다.

문서: https://docs.discord.com/developers/resources/message
      https://docs.discord.com/developers/resources/webhook
웹훅 주소와 봇 토큰은 비밀번호다. 이것과 글 내용은 오류 메시지와 로그에 넣지 않는다.
"""

import logging
import os
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from uuid import UUID

from requests import RequestException, Response, Session
from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as DbSession

from globee.core import connections
from globee.core.contract import SKIPPED, Action
from globee.core.db import transaction
from globee.core.errors import (
    LookupUnavailable,
    RejectedError,
    ResultUnknownError,
    RetryableError,
)
from globee.core.models import MessagePost
from globee.core.retry import retry_read

log = logging.getLogger(__name__)
READ_TIMEOUT = 10
WRITE_TIMEOUT = 15
MAX_CONTENT = 2000
WEBHOOK_URL = re.compile(
    r"https://((ptb|canary)\.)?discord(app)?\.com/api/(v\d+/)?webhooks/\d+/[\w-]+/?"
)
UNKNOWN_MESSAGE = 10008  # 웹훅이 없으면 10015, 채널이 없으면 10003이라 구분된다
BOT_API = "https://discord.com/api/v10/channels"
BOT_TOKEN = re.compile(r"[\w.-]+")
# Discord API를 직접 부를 때 요구하는 모양
USER_AGENT = "DiscordBot (https://discord.com, 1.0)"


def _hide_webhook(record: logging.LogRecord) -> bool:
    """urllib3는 요청 경로를 로그에 적는다. 그 안의 웹훅 토큰을 가린다."""
    message = record.getMessage()
    if "/webhooks/" in message:
        record.msg = re.sub(r"/webhooks/[^\s\"')]+", "/webhooks/***", message)
        record.args = ()
    return True


for _name in ("urllib3.connectionpool", "urllib3.connection"):
    logging.getLogger(_name).addFilter(_hide_webhook)


class Discord:
    def __init__(
        self,
        session: Session,
        webhook_url: str,
        db: Callable[[], AbstractContextManager[DbSession]] = transaction,
        post_path: str = "",
    ) -> None:
        """url/messages/{id}로 조회하고 지운다. 웹훅은 url에 바로 올리고,
        봇은 채널 주소를 url로 주고 post_path="/messages"에 올린다."""
        self.session = session
        self.url = webhook_url.rstrip("/")
        self.post_url = self.url + post_path
        self.db = db
        parts = self.url.split("/")
        self.bot = bool(post_path)
        # 저장하는 글 ID 앞에 적는 "올린 곳". 채널 번호나 웹훅 번호라 비밀이 아니다
        self.place = f"ch{parts[-1]}" if self.bot else f"wh{parts[-2]}"
        # 웹훅으로 올린 글을 찾을 때 쓴다. 봇이면 open_discord가 넣어 준다
        self.webhook: Discord | None = None if self.bot else self

    def post(self, data: dict, marker: str) -> str:
        """data: content"""
        content = data.get("content")
        if not isinstance(content, str) or not content.strip():
            raise RejectedError("올릴 글이 비어 있습니다")
        if len(content) > MAX_CONTENT:
            raise RejectedError(f"글이 {MAX_CONTENT}자를 넘습니다")

        # 보내기 전에 "보내는 중"을 먼저 저장한다. 표식이 PK라서 한쪽만 적을 수 있다
        with self.db() as db:
            claimed = db.scalar(
                insert(MessagePost)
                .values(
                    marker=marker,
                    run_id=UUID(marker.split(":")[0]),
                    status="sending",
                )
                .on_conflict_do_nothing(index_elements=["marker"])
                .returning(MessagePost.marker)
            )
        if not claimed:
            with self.db() as db:
                before = db.get(MessagePost, marker)
            if before and before.status == "sent" and before.message_id:
                return before.message_id
            raise ResultUnknownError("같은 글을 보내는 중이거나 결과를 모릅니다")

        response = self._post(content)
        # 결과를 모르면 "보내는 중"을 남기고 다시 보내지 않는다
        unknown = "글이 올라갔는지 알 수 없습니다"
        if response is None:
            raise ResultUnknownError(unknown)
        if 300 <= response.status_code < 500:  # 분명한 거절. 429도 올라가지 않았다
            with self.db() as db:
                db.execute(delete(MessagePost).where(MessagePost.marker == marker))
            raise RejectedError(f"글 올리기 거절: {response.status_code}")
        message_id = _message_id(response)
        if message_id is None:
            raise ResultUnknownError(unknown)
        message_id = f"{self.place}:{message_id}"

        try:
            with self.db() as db:
                db.execute(
                    update(MessagePost)
                    .where(MessagePost.marker == marker)
                    .values(status="sent", message_id=message_id)
                )
        except SQLAlchemyError:  # "보내는 중"이 남아 있어 다시 보내지 않는다
            raise ResultUnknownError("올렸지만 기록하지 못했습니다") from None
        return message_id

    def notify(self, content: str) -> None:
        """알림 한 건. 되돌리지 않아 message_posts에 적지 않는다."""
        response = self._post(content[:MAX_CONTENT])
        if response is None:
            raise ResultUnknownError("알림이 갔는지 알 수 없습니다")
        if response.status_code == 429:
            raise RetryableError("알림이 몰려 잠시 뒤에 보내야 합니다")
        if response.status_code >= 300:
            raise RejectedError(f"알림 거절: {response.status_code}")

    def _post(self, content: str) -> Response | None:
        return self._send(
            "POST",
            self.post_url,
            WRITE_TIMEOUT,
            # 웹훅은 이것이 있어야 올라간 메시지의 ID를 준다. 봇은 늘 준다
            params={"wait": "true"} if self.post_url == self.url else None,
            json={"content": content, "allowed_mentions": {"parse": []}},
        )

    def find(self, marker: str) -> str | None:
        with self.db() as db:
            post = db.get(MessagePost, marker)
        if post is None:
            return None
        if post.status != "sent":
            raise LookupUnavailable("글이 올라갔는지 확인할 수 없습니다")
        return post.message_id

    def _at(self, external_id: str) -> "tuple[Discord, str] | None":
        """그 글을 올린 쪽과 글 주소. 지금 설정으로 닿을 수 없으면 None.

        다른 곳에 물으면 "없는 글"이라고 답해서, 지운 것으로 잘못 알게 된다.
        """
        place, _, message_id = external_id.rpartition(":")
        if not place:  # 올린 곳을 적기 전의 글은 웹훅이 올렸다
            found = self.webhook
        else:
            known = (self, self.webhook)
            found = next((d for d in known if d and d.place == place), None)
            if found is None and self.bot and place.startswith("ch"):  # 채널을 바꿨다
                url = f"{BOT_API}/{place[2:]}"
                found = Discord(self.session, url, self.db, "/messages")
        if found is None:
            return None
        return found, f"{found.url}/messages/{message_id}"

    def exists(self, external_id: str) -> bool:
        at = self._at(external_id)
        if at is None:
            raise LookupUnavailable("어디에 올린 글인지 몰라 확인하지 못했습니다")
        client, url = at

        def once() -> Response:
            response = client._send("GET", url, READ_TIMEOUT)
            if response is None or response.status_code == 429:
                raise RetryableError("Discord를 조회할 수 없습니다")
            return response

        try:
            response = retry_read(once)
        except RetryableError:
            raise LookupUnavailable("Discord를 조회할 수 없습니다") from None
        if _is_missing_message(response):
            return False
        if _message_id(response) is None:  # 웹훅이 없는 404도 여기다
            raise LookupUnavailable(f"글 조회 실패: {response.status_code}")
        return True

    def delete(self, external_id: str) -> None:
        at = self._at(external_id)
        if at is None:
            raise RejectedError("어디에 올린 글인지 몰라 지우지 못했습니다")
        client, url = at
        response = client._send("DELETE", url, WRITE_TIMEOUT)
        if response is None:
            raise ResultUnknownError("글이 지워졌는지 알 수 없습니다")
        if response.status_code != 204 and not _is_missing_message(response):
            raise RejectedError(f"글 삭제 거절: {response.status_code}")

    def post_message_action(self) -> Action:
        return Action(
            name="discord.post_message",
            do=self.post,
            undo=self.delete,
            verify=self.exists,
            find_existing=self.find,
        )

    def _send(self, method: str, url: str, timeout: int, **kwargs) -> Response | None:
        """결과를 알 수 없으면(응답 없음, Discord 쪽 오류) None."""
        try:
            # 다른 주소로 따라가면 POST가 GET으로 바뀌어, 안 올리고도 성공처럼 보인다
            response = self.session.request(
                method, url, timeout=timeout, allow_redirects=False, **kwargs
            )
        except (
            RequestException
        ):  # 이 예외에는 주소나 토큰이 들어 있어 밖으로 내지 않는다
            return None
        return None if response.status_code >= 500 else response


class _Unlinked(Discord):
    """Discord를 연결하지 않은 남의 글로브. 승인한 일의 글 올리기만 건너뛴다.

    알림(notify)은 그대로 실패한다. 연결을 지워서 닿지 않는 옛 글은 지웠다고 하지 않는다.
    """

    def __init__(self, missing: connections.NotLinked) -> None:
        self.missing = missing

    def notify(self, content: str) -> None:
        raise self.missing

    def exists(self, external_id: str) -> bool:
        raise LookupUnavailable("Discord 연결이 없어 확인하지 못했습니다")

    def delete(self, external_id: str) -> None:
        raise RejectedError("Discord 연결이 없어 올린 글을 지우지 못했습니다")

    def post_message_action(self) -> Action:
        return Action(
            name="discord.post_message",
            do=lambda data, marker: SKIPPED,
            undo=self.delete,
            verify=self.exists,
            find_existing=lambda marker: None,
        )


def _message_id(response: Response) -> str | None:
    """200으로 받은 메시지의 ID. 읽을 수 없으면 None."""
    if response.status_code != 200:
        return None
    try:
        message_id = response.json()["id"]
    except (ValueError, KeyError, TypeError):
        return None
    return message_id if isinstance(message_id, str) and message_id else None


def _is_missing_message(response: Response) -> bool:
    if response.status_code != 404:
        return False
    try:
        return response.json()["code"] == UNKNOWN_MESSAGE
    except (ValueError, KeyError, TypeError):
        return False


def channel_for(name: str) -> str:
    """그 요정의 채널 번호. DISCORD_CHANNEL_ID_<NAME>이 없거나 숫자가 아니면 공용 채널.

    organizer는 calendar의 채널을 같이 쓰고, forge는 늘 공용 채널이다.
    """
    if name == "forge":
        return os.environ.get("DISCORD_CHANNEL_ID", "")
    name = "calendar" if name == "organizer" else name
    own = os.environ.get(f"DISCORD_CHANNEL_ID_{name.upper()}", "")
    if own.isdecimal() and int(own):
        return own
    if own:
        log.warning(
            "DISCORD_CHANNEL_ID_%s가 숫자가 아니라 공용 채널을 씁니다", name.upper()
        )
    return os.environ.get("DISCORD_CHANNEL_ID", "")


def open_discord(name: str) -> Discord:
    """DISCORD_BOT_TOKEN과 채널 번호(channel_for)가 있으면 봇이 그 채널에 올린다.
    없으면 name(dog, fridge...)의 DISCORD_WEBHOOK_<NAME>을 읽는다."""
    # 연결한 글로브는 그 웹훅만 쓴다. .env의 봇과 채널은 주인의 것이다
    try:
        linked = connections.lookup("discord")
    except connections.NotLinked as error:
        return _Unlinked(error)
    if linked:
        if not WEBHOOK_URL.fullmatch(linked):
            raise RejectedError("연결한 값이 Discord 웹훅 주소가 아닙니다")
        return Discord(Session(), linked)
    key = f"DISCORD_WEBHOOK_{name.upper()}"
    url = os.environ.get(key, "")
    webhook = Discord(Session(), url) if WEBHOOK_URL.fullmatch(url) else None
    token = os.environ.get("DISCORD_BOT_TOKEN", "")
    channel = channel_for(name)
    # .env.example의 예시 값은 없는 것으로 본다
    if (
        token != "your-bot-token"
        and BOT_TOKEN.fullmatch(token)
        and channel.isdigit()
        and int(channel)
    ):
        session = Session()
        session.headers.update(
            {"Authorization": f"Bot {token}", "User-Agent": USER_AGENT}
        )
        bot = Discord(session, f"{BOT_API}/{channel}", post_path="/messages")
        bot.webhook = webhook  # 봇으로 바꾸기 전에 올린 글을 확인하고 지운다
        return bot
    if webhook is None:  # 보내기 전에 막아야 "결과 모름"이 되지 않는다
        raise RejectedError(f"{key}가 없거나 Discord 웹훅 주소가 아닙니다")
    return webhook
