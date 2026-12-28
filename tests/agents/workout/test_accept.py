from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import date
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from globee.agents.workout import WorkoutAgent
from globee.agents.workout.config import WorkoutConfig
from globee.agents.workout.models import WorkoutLog
from globee.core.contract import PlatformContext
from globee.core.db import engine, migrate
from globee.core.errors import InvalidInput
from globee.core.models import AffinityEvent, AgentInstallation, Workspace
from globee.core.runner import Runner

TODAY = date(2026, 12, 24)
SPOT = {"lat": 37.5, "lon": 127.0}  # 가상 위치
LOG = {
    "category": "상체",
    "text": "벤치 5x5 60",
    "done_on": "2026-12-23",
    "input_key": "save-1",
}


@pytest.fixture
def agent(session):
    return WorkoutAgent(db=lambda: nullcontext(session), today=lambda: TODAY)


@pytest.fixture
def installation(install):
    return install(agent="workout")


def _ctx(installation, **config):
    return PlatformContext(
        workspace_id="globe-1",
        installation_id=str(installation),
        config=WorkoutConfig(**SPOT, **config),
    )


def _count(session):
    return session.scalar(select(func.count()).select_from(WorkoutLog))


def test_saves_log_as_pending(session, agent, installation):
    log_id = agent.accept(_ctx(installation), LOG)

    log = session.get(WorkoutLog, log_id)
    assert log.category == "상체"
    assert log.raw_text == "벤치 5x5 60"
    assert log.done_on == date(2026, 12, 23)
    assert log.parse_status == "pending"


def test_same_input_key_saves_once(session, agent, installation):
    session.get(AgentInstallation, installation).config = SPOT
    session.flush()
    runner = Runner([agent], db=lambda: nullcontext(session))
    first = runner.submit(installation, LOG)
    second = runner.submit(installation, LOG)  # 저장 버튼을 두 번 누름

    assert first == second
    assert _count(session) == 1
    assert session.scalar(select(func.count()).select_from(AffinityEvent)) == 1


def test_same_text_on_another_day_is_a_new_log(session, agent, installation):
    agent.accept(_ctx(installation), LOG)
    agent.accept(
        _ctx(installation), {**LOG, "done_on": "2026-12-24", "input_key": "save-2"}
    )

    assert _count(session) == 2


def test_text_is_saved_without_outer_spaces(session, agent, installation):
    log_id = agent.accept(_ctx(installation), {**LOG, "text": "  벤치 5x5 60\n"})

    assert session.get(WorkoutLog, log_id).raw_text == "벤치 5x5 60"


@pytest.mark.parametrize(
    "changes",
    [
        {"done_on": "2026-12-24"},  # 오늘
        {"done_on": "2026-12-10"},  # 14일 전
        {"text": "가" * 200},
    ],
)
def test_edges_are_accepted(session, agent, installation, changes):
    agent.accept(_ctx(installation), {**LOG, **changes})

    assert _count(session) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"category": None},
        {"category": "등"},
        {"text": None},
        {"text": "   "},
        {"text": "가" * 201},
        {"text": "벤치\x00"},  # Postgres text에 넣을 수 없는 글자
        {"done_on": None},
        {"done_on": "어제"},
        {"done_on": 20261223},
        {"done_on": "20261223"},
        {"done_on": "2026-W52-3"},
        {"done_on": "2026-12-25"},  # 내일
        {"done_on": "2026-12-09"},  # 15일 전
        {"input_key": None},
        {"input_key": "  "},
        {"input_key": "save\x00key"},
        {"input_key": "k" * 101},
    ],
)
def test_bad_input_is_not_saved(session, agent, installation, changes):
    with pytest.raises(InvalidInput):
        agent.accept(_ctx(installation), {**LOG, **changes})

    assert _count(session) == 0
    assert session.scalar(select(func.count()).select_from(AffinityEvent)) == 0


def test_category_must_be_in_my_split(session, agent, installation):
    ctx = _ctx(installation, split=["상체", "하체"])

    with pytest.raises(InvalidInput):
        agent.accept(ctx, {**LOG, "category": "유산소"})


def test_error_message_hides_user_text(agent, installation):
    with pytest.raises(InvalidInput) as caught:
        agent.accept(_ctx(installation), {**LOG, "text": "비밀 기록 " * 35})

    assert "비밀" not in str(caught.value)


def test_runner_submit_reaches_accept(session, agent, installation):
    session.get(AgentInstallation, installation).config = SPOT
    session.flush()
    runner = Runner([agent], db=lambda: nullcontext(session))

    log_id = runner.submit(installation, LOG)

    assert session.get(WorkoutLog, log_id).input_key == "save-1"


def test_concurrent_same_input_key_saves_one_pending_log(session):
    db_engine = engine()
    schema = f"test_{uuid4().hex}"
    with db_engine.begin() as conn:
        conn.execute(text(f"create schema {schema}"))
    try:
        with db_engine.begin() as conn:
            conn.execute(text(f"set local search_path to {schema}"))
            migrate(conn)
            with Session(conn) as setup:
                globe = Workspace(owner_user_id="user-1", name="concurrent")
                setup.add(globe)
                setup.flush()
                installation = AgentInstallation(
                    workspace_id=globe.id, agent="workout", config=SPOT
                )
                setup.add(installation)
                setup.flush()
                installation_id = installation.id

        ready = Barrier(2, timeout=10)

        @contextmanager
        def scoped_db():
            with Session(db_engine, expire_on_commit=False) as request, request.begin():
                request.execute(text(f"set local search_path to {schema}"))
                request.execute(text("set local statement_timeout to '10s'"))
                yield request

        @contextmanager
        def concurrent_db():
            with scoped_db() as request:
                ready.wait()
                yield request

        agent = WorkoutAgent(db=concurrent_db, today=lambda: TODAY)
        agent.run_on_accept = False  # 이번 시험은 접수와 보상만 검증한다
        runner = Runner([agent], db=scoped_db)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(
                lambda _: runner.submit(installation_id, LOG), range(2)
            )

        with Session(db_engine) as saved:
            saved.execute(text(f"set local search_path to {schema}"))
            [log] = saved.scalars(select(WorkoutLog))
            assert first == second == str(log.id)
            assert log.parse_status == "pending"
            [reward] = saved.scalars(select(AffinityEvent))
            assert reward.dedup_key == f"workout_log:{log.id}"
    finally:
        with db_engine.begin() as conn:
            conn.execute(text(f"drop schema {schema} cascade"))


def test_reward_failure_does_not_prevent_workout_storage_and_retry_can_credit(
    session, agent, installation, monkeypatch
):
    session.get(AgentInstallation, installation).config = {
        **SPOT,
        "affinity_points": 17,
    }
    session.flush()
    runner = Runner([agent], db=lambda: nullcontext(session))

    def unavailable(*args):
        raise RuntimeError("reward storage unavailable")

    with monkeypatch.context() as patch:
        patch.setattr("globee.core.store.add_affinity", unavailable)
        log_id = runner.submit(installation, LOG)

    assert session.get(WorkoutLog, log_id).parse_status == "pending"
    assert session.scalar(select(AffinityEvent)) is None

    assert runner.submit(installation, LOG) == log_id
    [reward] = session.scalars(select(AffinityEvent))
    assert (reward.reason, reward.dedup_key, reward.points) == (
        "workout_log",
        f"workout_log:{log_id}",
        17,
    )
