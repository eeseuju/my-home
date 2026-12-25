"""outbox에 쌓인 알림을 보낸다. 쌓는 일은 store.set_status가 상태 변경과 함께 한다.

보내는 함수는 밖에서 받는다. core는 Discord를 모른다.
알림은 되돌리지 않고 message_posts에도 적지 않는다.
"""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, time
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from globee.core import store
from globee.core.contract import ASKING, Agent, AgentConfig
from globee.core.errors import RetryableError
from globee.core.states import RunStatus as S

log = logging.getLogger(__name__)
SEOUL = ZoneInfo("Asia/Seoul")
MAX_TRIES = 3
LINES = {
    S.WAITING_APPROVAL: "승인을 기다려요. 24시간 안에 결정해 주세요.",
    S.SUCCEEDED: "승인한 일을 마쳤어요.",
    S.SKIPPED: "이번에는 진행하지 않았어요.",
    S.FAILED: "처리하지 못했어요.",
    S.EXPIRED: "승인 시간이 지나 진행하지 않았어요.",
    S.COMPENSATED: "도중에 실패해서 만든 것을 모두 되돌렸어요.",
    S.MANUAL_REQUIRED: "⚠️ 자동으로 끝내지 못했어요. 직접 확인해 주세요.",
}

# (에이전트 이름, 글). 못 보내면 예외, 잠깐 안 받는 것이면 RetryableError
Send = Callable[[str, str], object]


def send_pending(
    db: Callable[[], AbstractContextManager[Session]],
    agents: dict[str, Agent],
    send: Send,
    base_url: str,
    now: datetime | None = None,
    bot_agents: tuple[str, ...] = (),
    bot_owner: str = "",
) -> None:
    """보낼 알림을 한 줄씩 보낸다. 한 줄이 실패해도 나머지는 계속한다."""
    now = (now or datetime.now(SEOUL)).astimezone(SEOUL)
    with db() as session:
        found = store.find_pending_notices(session)
    for notice_id, tries in found:
        try:
            _send_one(
                db,
                agents,
                send,
                base_url,
                now.time(),
                notice_id,
                tries,
                bot_agents,
                bot_owner,
            )
        except Exception as error:
            log.error("알림 처리 실패 (%s)", type(error).__name__)


def _send_one(
    db: Callable[[], AbstractContextManager[Session]],
    agents: dict[str, Agent],
    send: Send,
    base_url: str,
    now: time,
    notice_id: UUID,
    tries: int,
    bot_agents: tuple[str, ...],
    bot_owner: str,
) -> None:
    # 줄을 잠근 채 보내고 결과까지 저장해서, 서버가 둘이어도 한 쪽만 보낸다.
    # 보낸 뒤 응답이나 저장을 놓치면 두 번 갈 수 있다. 빠지는 것보다 낫다
    with db() as session:
        notice = store.claim_notice(session, notice_id, tries)
        if notice is None:  # 다른 서버가 잡았거나 이미 처리했다
            return
        status, name, config, enabled, globe = store.get_notice_target(
            session, notice.run_id
        )
        if notice.kind == "approval_request" and status != S.WAITING_APPROVAL:
            session.delete(notice)  # 이미 결정돼서 물을 것이 없다
            return
        # 꺼져 있으면 승인할 수 없다. 곧 만료되거나 다시 켜질 때까지 둔다
        if notice.kind == "approval_request" and not enabled:
            return
        # 봇이 맡은 것은 두 번 보내지 않는다. 승인 요청은 봇이 카드를 올리고,
        # 결과는 카드가 있을 때만 봇이 올린다. 카드 전에 끝난 실행은 여기서 알린다
        # 꺼진 것은 봇이 보지 않으니 여기서 알린다
        covered = (
            enabled
            and bot_agents  # 비어 있으면 봇을 안 쓴다
            and name in agents  # 봇은 그 글로브의 등록된 에이전트를 모두 맡는다
            # 봇은 글로브 하나만 맡는다. 봇이 나중에 켜질 수 있어 보낼 때마다 본다
            and globe == store.find_bot_globe(session, bot_owner, bot_agents)
            and (
                notice.kind == "approval_request"
                or store.has_bot_card(session, notice.run_id)
            )
        )
        dead = covered and not store.bot_alive(session, globe)
        if covered and not dead:
            session.delete(notice)
            return
        agent = agents.get(name)
        if agent is None:
            return
        event = S(notice.payload["status"])
        notices = getattr(agent, "notices", None)
        line = notices.get(event) if isinstance(notices, dict) else None
        if not isinstance(line, str):  # 안 적었거나 잘못 적었으면 기본 문구
            line = LINES[event]
        if not line.strip():
            if event != S.MANUAL_REQUIRED:  # 사람이 꼭 확인해야 해서 끌 수 없다
                session.delete(notice)  # 에이전트가 끈 알림. 쌓아 두지 않는다
                return
            line = LINES[event]
        if is_quiet(agent, config, now):
            return

        text = f"[{agent.title}] {line}"
        reason = notice.payload.get("skip_reason")
        if reason == ASKING:
            text = f"[{agent.title}] {ASKING}. 질문에 답해 주세요."
        elif reason:
            text += f" 이유: {reason}"
        if dead:
            text += " (봇이 꺼져 있어 여기로 알려요)"
        if notice.kind == "approval_request" and _is_url(base_url):
            text += f"\n{base_url.rstrip('/')}/approvals/{notice.run_id}"

        try:
            send(name, text)
        except (
            RetryableError
        ):  # 몰려서 안 받은 것은 실패로 세지 않고 다음 회차에 보낸다
            return
        except Exception as error:
            failure = type(error).__name__
            log.error("알림 보내기 실패: %s (%s)", name, failure)
            notice.tries += 1
            if notice.tries >= MAX_TRIES:
                notice.status = "failed"
                store.record_notice_failure(
                    session, notice.run_id, notice.kind, failure
                )
        else:
            notice.status = "sent"


def is_quiet(agent: Agent, config: dict, now: time) -> bool:
    """이 에이전트의 방해 금지 시간인지. 웹훅과 봇이 같이 쓴다."""
    return _is_quiet(_quiet_hours(agent, config), now)


def _quiet_hours(agent: Agent, config: dict) -> str:
    """AgentConfig를 물려받지 않았거나 설정이 틀리면 기본값."""
    try:
        loaded = agent.config_model(**config)
        if isinstance(loaded, AgentConfig):
            return loaded.quiet_hours
    except Exception as error:  # 설정이 틀려도 알림은 보낸다
        log.warning("설정을 읽지 못함: %s (%s)", agent.name, type(error).__name__)
    return AgentConfig().quiet_hours


def _is_quiet(hours: str, now: time) -> bool:
    """'HH:MM-HH:MM'. 시작은 포함하고 끝은 뺀다. 비었거나 같으면 방해 금지 없음."""
    if not hours:
        return False
    start, end = (time.fromisoformat(part) for part in hours.split("-"))
    if start <= end:
        return start <= now < end
    return now >= start or now < end


def _is_url(value: str) -> bool:
    parts = urlsplit(value)
    return parts.scheme in ("http", "https") and bool(parts.netloc)
