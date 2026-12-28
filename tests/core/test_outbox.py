"""알림 쌓기와 보내기. 진짜 Discord 대신 가짜 전송 함수를 쓴다."""

import threading
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import TypedDict
from uuid import uuid4

import pytest
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.orm import sessionmaker

from globee.core import store
from globee.core.contract import AgentConfig
from globee.core.db import engine, migrate
from globee.core.errors import RetryableError
from globee.core.models import (
    AgentInstallation,
    Approval,
    Audit,
    Outbox,
    Run,
    Workspace,
)
from globee.core.outbox import SEOUL
from globee.core.runner import Runner
from globee.core.scheduler import create_scheduler
from globee.core.states import RunStatus as S
from tests.fake_agent import FakeAgent

NOON = datetime(2026, 12, 24, 12, 0, tzinfo=SEOUL)


class Sender:
    def __init__(self, broken=()):
        self.sent: list[tuple[str, str]] = []
        self.broken = set(broken)

    def __call__(self, agent, content):
        if agent in self.broken:
            raise RuntimeError("https://discord.com/api/webhooks/1/SECRET")
        self.sent.append((agent, content))


class OtherAgent(FakeAgent):
    name = "other"


@pytest.fixture
def sender():
    return Sender()


@pytest.fixture
def agent():
    return FakeAgent()


@pytest.fixture
def runner(session, agent, sender):
    return Runner(
        [agent, OtherAgent()],
        db=lambda: nullcontext(session),
        send=sender,
        approval_base_url="https://web.example/",
    )


def start(runner, installation, value="비밀 매물 주소"):
    agent, ctx = runner._load(installation)
    agent.accept(ctx, {"text": value})
    return runner.run_pending(installation)[-1]


def notices(session, run_id=None):
    query = select(Outbox).execution_options(populate_existing=True)
    if run_id:
        query = query.where(Outbox.run_id == run_id)
    return {n.kind: n for n in session.scalars(query)}


def test_job_registered_only_with_sender():
    ids = {j.id for j in create_scheduler(Runner([], send=Sender())).get_jobs()}
    assert "send_notifications" in ids
    ids = {j.id for j in create_scheduler(Runner([])).get_jobs()}
    assert "send_notifications" not in ids


def test_request_and_result(session, runner, sender, install):
    run_id = start(runner, install())
    assert notices(session)["approval_request"].payload == {
        "status": S.WAITING_APPROVAL
    }
    runner.send_notifications(NOON)
    [(name, content)] = sender.sent
    assert name == "fake"
    assert content.startswith("[연습용] 🕯️ 이대로 해도 될까요?")
    assert content.endswith(f"\nhttps://web.example/approvals/{run_id}")
    assert "비밀" not in content

    runner.decide(run_id, approved=True, by="user-1")
    assert notices(session)["result"].payload == {"status": S.SUCCEEDED}
    runner.send_notifications(NOON)
    runner.send_notifications(NOON)
    assert len(sender.sent) == 2
    assert "/approvals/" not in sender.sent[1][1]
    assert {n.status for n in notices(session).values()} == {"sent"}


@pytest.mark.parametrize("url", ["", "your-web-url"])
def test_no_link_without_real_url(runner, sender, install, url):
    runner.approval_base_url = url
    start(runner, install())
    runner.send_notifications(NOON)
    assert "/approvals/" not in sender.sent[0][1]


def test_decided_request_is_removed_and_rejection_is_silent(
    session, runner, sender, install
):
    run_id = start(runner, install())
    runner.decide(run_id, approved=False, by="user-1")
    runner.send_notifications(NOON)
    assert notices(session) == {}
    assert sender.sent == []


def test_skipped_without_reason_is_silent(session, runner, install):
    start(runner, install(), "할 일 없음")
    assert notices(session) == {}


class _Skip(TypedDict, total=False):
    item: dict
    skip_reason: str


class SkippingAgent(FakeAgent):
    def build_graph(self, ctx):
        graph = StateGraph(_Skip)
        graph.add_node("plan", lambda state: {"skip_reason": "비가 와요"})
        graph.add_edge(START, "plan")
        graph.add_edge("plan", END)
        return graph


def test_skipped_with_reason(session, sender, install):
    runner = Runner([SkippingAgent()], db=lambda: nullcontext(session), send=sender)
    start(runner, install())
    assert notices(session)["result"].payload == {
        "status": S.SKIPPED,
        "skip_reason": "비가 와요",
    }
    runner.send_notifications(NOON)
    assert "이유: 비가 와요" in sender.sent[0][1]


@pytest.mark.parametrize(
    "path",
    [
        [S.FAILED],
        [S.VALIDATED, S.PLANNED, S.WAITING_APPROVAL, S.EXECUTING, S.MANUAL_REQUIRED],
        [
            S.VALIDATED,
            S.PLANNED,
            S.WAITING_APPROVAL,
            S.EXECUTING,
            S.COMPENSATING,
            S.COMPENSATED,
        ],
    ],
)
def test_every_ending_is_queued(session, install, path):
    run_id, _ = store.create_run(session, install(), "k")
    now = S.RECEIVED
    for new in path:
        store.set_status(session, run_id, now, new, error="X")
        now = new
    assert notices(session)["result"].payload == {"status": path[-1]}


def test_expiry_and_close_stale_queue_results(session, runner, sender, install):
    old = start(runner, install("a"))
    stuck = start(runner, install("b"))
    session.execute(
        update(Approval).where(Approval.run_id == old).values(expires_at=func.now())
    )
    session.execute(
        update(Run)
        .where(Run.id == stuck)
        .values(status=S.EXECUTING, updated_at=func.now() - timedelta(minutes=11))
    )
    runner.expire_approvals()
    runner.close_stale()
    assert notices(session, old)["result"].payload == {"status": S.EXPIRED}
    assert notices(session, stuck)["result"].payload == {"status": S.MANUAL_REQUIRED}
    runner.send_notifications(NOON)
    assert len(sender.sent) == 2  # 끝난 실행의 승인 요청은 안 간다
    assert any("직접 확인해 주세요" in content for _, content in sender.sent)


def test_three_failures_then_failed(session, runner, sender, install, caplog):
    sender.broken = {"fake"}
    bad = start(runner, install("a"))
    good = start(runner, install("b", agent="other"))

    for _ in range(4):
        runner.send_notifications(NOON)

    failed = notices(session, bad)["approval_request"]
    assert (failed.status, failed.tries) == ("failed", 3)
    assert notices(session, good)["approval_request"].status == "sent"
    assert [name for name, _ in sender.sent] == ["other"]
    assert store.get_run(session, bad).status == S.WAITING_APPROVAL
    [audit] = session.scalars(select(Audit).where(Audit.event == "notify_failed"))
    assert audit.detail == {"kind": "approval_request", "error": "RuntimeError"}
    assert "SECRET" not in caplog.text


class QuietConfig(AgentConfig):
    quiet_hours: str = "23:00-06:30"


def test_long_reason_becomes_one_short_line(session, sender, install):
    class Reason(FakeAgent):
        def build_graph(self, ctx):
            graph = StateGraph(_Skip)
            reason = "비가\x00 와요\n[연습용] 승인한 일을 마쳤어요. " + "가" * 500
            graph.add_node("plan", lambda state: {"skip_reason": reason})
            graph.add_edge(START, "plan")
            graph.add_edge("plan", END)
            return graph

    runner = Runner([Reason()], db=lambda: nullcontext(session), send=sender)
    start(runner, install())
    saved = notices(session)["result"].payload["skip_reason"]
    assert saved.startswith("비가 와요 [연습용] 승인한")
    assert len(saved) == 200


def test_rate_limit_is_not_counted(session, runner, sender, install, monkeypatch):
    start(runner, install())

    def busy(agent, content):
        raise RetryableError

    monkeypatch.setattr(runner, "send", busy)
    for _ in range(5):
        runner.send_notifications(NOON)
    notice = notices(session)["approval_request"]
    assert (notice.status, notice.tries) == ("pending", 0)

    monkeypatch.setattr(runner, "send", sender)
    runner.send_notifications(NOON)
    assert len(sender.sent) == 1


@pytest.mark.parametrize(
    "hours, clock, sends",
    [
        (None, "22:59", True),
        (None, "23:00", False),
        (None, "07:59", False),
        (None, "08:00", True),
        ("23:00-06:30", "06:30", True),
        ("13:00-14:00", "13:30", False),
        ("13:00-14:00", "23:30", True),
        ("엉터리", "23:30", False),  # 기본값
        ("25:00-08:00", "12:00", True),
        ("", "23:30", True),  # 방해 금지 없음
    ],
)
def test_quiet_hours(session, agent, runner, sender, install, hours, clock, sends):
    installation = install()
    if hours is not None:
        agent.config_model = QuietConfig
        session.execute(
            update(AgentInstallation)
            .where(AgentInstallation.id == installation)
            .values(config={"quiet_hours": hours})
        )
    run_id, _ = store.create_run(session, installation, "k")
    store.set_status(session, run_id, S.RECEIVED, S.FAILED)
    hour, minute = map(int, clock.split(":"))

    runner.send_notifications(NOON.replace(hour=hour, minute=minute))

    assert bool(sender.sent) == sends
    assert notices(session)["result"].status == ("sent" if sends else "pending")


@pytest.mark.parametrize("hours", ["23:00", "25:00-08:00", "1-2", 1])
def test_wrong_quiet_hours_is_rejected(hours):
    for model in (AgentConfig, QuietConfig):  # 기본값을 바꾼 자식도 검사한다
        with pytest.raises(ValidationError):
            model(quiet_hours=hours)


def test_wrong_default_in_code_does_not_stop_notices(
    session, agent, runner, sender, install, monkeypatch
):
    class Wrong(AgentConfig):
        quiet_hours: str = "엉터리"

    start(runner, install())
    monkeypatch.setattr(agent, "config_model", Wrong)
    runner.send_notifications(NOON)
    assert len(sender.sent) == 1


def test_broken_config_uses_default(session, runner, sender, install):
    installation = install()
    start(runner, installation)
    session.execute(
        update(AgentInstallation).values(config={"prefix": "x" * 100, "quiet_hours": 1})
    )
    runner.send_notifications(NOON.replace(hour=23, minute=30))
    assert sender.sent == []
    runner.send_notifications(NOON)
    assert len(sender.sent) == 1


@pytest.fixture
def real_db():
    """저장 취소와 동시 전송은 진짜로 저장해야 볼 수 있다."""
    if engine().url.host not in (None, "localhost", "127.0.0.1"):
        pytest.skip("진짜로 저장하는 시험은 내 컴퓨터의 DB와 CI에서만 한다")
    schema = f"test_{uuid4().hex}"
    with engine().begin() as conn:
        conn.execute(text(f"create schema {schema}"))
    own = create_engine(
        engine().url, connect_args={"options": f"-c search_path={schema}"}
    )
    try:
        with own.begin() as conn:
            migrate(conn)
        sessions = sessionmaker(own, expire_on_commit=False)
        with sessions.begin() as session:
            globe = Workspace(owner_user_id="user-1", name="my-home")
            session.add(globe)
            session.flush()
            installation = AgentInstallation(workspace_id=globe.id, agent="fake")
            session.add(installation)
            session.flush()
            run_id, _ = store.create_run(session, installation.id, "k")
        yield sessions, run_id
    finally:
        own.dispose()
        with engine().begin() as conn:
            conn.execute(text(f"drop schema {schema} cascade"))


def test_rolled_back_status_leaves_no_notice(real_db):
    sessions, run_id = real_db
    with pytest.raises(RuntimeError), sessions.begin() as session:
        store.set_status(session, run_id, S.RECEIVED, S.FAILED)
        raise RuntimeError
    with sessions.begin() as session:
        assert notices(session) == {}
        assert store.get_run(session, run_id).status == S.RECEIVED


def test_two_servers_send_once(real_db):
    sessions, run_id = real_db
    with sessions.begin() as session:
        store.set_status(session, run_id, S.RECEIVED, S.FAILED)
    sending, release = threading.Event(), threading.Event()
    sent = []

    def slow(agent, content):
        sent.append(content)
        sending.set()
        release.wait(10)

    one = Runner([FakeAgent()], db=sessions.begin, send=slow)
    two = Runner([FakeAgent()], db=sessions.begin, send=slow)
    first = threading.Thread(target=one.send_notifications, args=[NOON])
    first.start()
    assert sending.wait(10)
    second = threading.Thread(target=two.send_notifications, args=[NOON])
    second.start()
    second.join(5)  # 잠긴 줄은 기다리지 않고 넘어간다
    finished_without_waiting = not second.is_alive()
    release.set()
    first.join(10)
    second.join(10)

    assert finished_without_waiting
    assert len(sent) == 1
    with sessions.begin() as session:
        assert notices(session)["result"].status == "sent"


def finished(session, installation, status, skip_reason=None):
    """status로 끝난 실행을 만든다."""
    run_id, _ = store.create_run(session, installation, "k")
    path = {
        S.FAILED: [S.FAILED],
        S.SKIPPED: [S.VALIDATED, S.SKIPPED],
        S.SUCCEEDED: [
            S.VALIDATED,
            S.PLANNED,
            S.WAITING_APPROVAL,
            S.EXECUTING,
            S.SUCCEEDED,
        ],
        S.MANUAL_REQUIRED: [
            S.VALIDATED,
            S.PLANNED,
            S.WAITING_APPROVAL,
            S.EXECUTING,
            S.MANUAL_REQUIRED,
        ],
    }[status]
    now = S.RECEIVED
    for new in path:
        store.set_status(
            session,
            run_id,
            now,
            new,
            skip_reason=skip_reason if new == S.SKIPPED else None,
        )
        now = new


@pytest.mark.parametrize(
    "status, notices, sent",
    [
        (S.FAILED, {S.FAILED: "못 읽었어요."}, "[연습용] 못 읽었어요."),
        (
            S.FAILED,
            {S.SUCCEEDED: ""},
            "[연습용] 🥲 하지 못했어요. 아무것도 바뀌지 않았어요",
        ),  # 안 적은 상태
        (S.SUCCEEDED, {S.SUCCEEDED: ""}, None),
        (S.SUCCEEDED, {S.SUCCEEDED: " \n "}, None),
        # 잘못 적은 문구 때문에 알림이 막히면 안 된다
        (
            S.FAILED,
            {S.FAILED: None},
            "[연습용] 🥲 하지 못했어요. 아무것도 바뀌지 않았어요",
        ),
        (S.FAILED, None, "[연습용] 🥲 하지 못했어요. 아무것도 바뀌지 않았어요"),
        (
            S.MANUAL_REQUIRED,
            {S.MANUAL_REQUIRED: ""},
            "[연습용] 🆘 끝까지 못 했어요. 직접 확인해 주세요",
        ),
        (
            S.MANUAL_REQUIRED,
            {S.MANUAL_REQUIRED: "일정을 확인해 주세요."},
            "[연습용] 일정을 확인해 주세요.",
        ),
    ],
)
def test_agent_notices(session, agent, runner, sender, install, status, notices, sent):
    agent.notices = notices
    finished(session, install(), status)

    runner.send_notifications(NOON)

    assert [content for _, content in sender.sent] == ([sent] if sent else [])
    left = session.scalars(select(Outbox.status)).all()
    assert left == (["sent"] if sent else [])  # 끈 알림은 pending으로 남지 않는다


def test_custom_skip_line_keeps_reason(session, agent, runner, sender, install):
    agent.notices = {S.SKIPPED: "이번엔 쉬어요."}
    finished(session, install(), S.SKIPPED, "빈 시간이 없어요")
    runner.send_notifications(NOON)
    assert sender.sent[0][1] == "[연습용] 이번엔 쉬어요.\n이유: 빈 시간이 없어요"


def test_turned_off_request_is_removed(session, agent, runner, sender, install):
    agent.notices = {S.WAITING_APPROVAL: ""}
    start(runner, install())
    runner.send_notifications(NOON.replace(hour=23, minute=30))  # 방해 금지 중에도
    assert sender.sent == []
    assert session.scalars(select(Outbox)).all() == []
