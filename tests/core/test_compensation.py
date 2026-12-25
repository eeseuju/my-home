"""중간에 실패하면 되돌리는지, 도중에 멈춘 실행을 정리하는지."""

from contextlib import nullcontext
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from globee.agents.fake import FakeAgent
from globee.core import store
from globee.core.contract import Action, Step
from globee.core.errors import LookupUnavailable, RejectedError, ResultUnknownError
from globee.core.models import Audit, Run
from globee.core.runner import Runner
from globee.core.states import InvalidTransition
from globee.core.states import RunStatus as S

SECRET = "비밀 원문"


class Tools(FakeAgent):
    """도구 a, b, c를 차례로 쓰는 에이전트. fail[(함수, 도구)]에 오류를 넣어 고장 낸다."""

    def __init__(self):
        super().__init__()
        self.fail = {}
        self.sticky = set()  # undo가 성공했다고 하는데 남아 있는 도구
        self.external = {}  # external_id -> 도구
        self.undone = []
        self.calls = [["a", "b"]]  # ctx.execute를 부를 때마다 쓸 도구

    def build_graph(self, ctx):
        graph = super().build_graph(ctx)

        def execute(state):
            for names in self.calls:
                ctx.execute([Step(f"tool.{n}", {"title": SECRET}, n) for n in names])
            return {}

        graph.nodes["execute"].runnable.func = execute
        return graph

    def actions(self, ctx):
        def check(what, name):
            if error := self.fail.get((what, name)):
                raise error(SECRET)

        def build(name):
            def do(data, marker):
                check("do", name)
                self.external[f"id-{name}"] = name
                return f"id-{name}"

            def find(marker):
                check("find", name)
                return f"id-{name}" if f"id-{name}" in self.external else None

            def undo(external_id):
                self.undone.append(name)
                check("undo", name)
                if name not in self.sticky:
                    self.external.pop(external_id, None)

            def verify(external_id):
                check("verify", name)
                return external_id in self.external

            return Action(f"tool.{name}", do, undo, verify, find)

        check("actions", "")
        return {f"tool.{name}": build(name) for name in "abc"}


@pytest.fixture
def agent():
    return Tools()


@pytest.fixture
def runner(session, agent):
    return Runner([agent], db=lambda: nullcontext(session))


@pytest.fixture
def start(runner, install):
    def _start():
        installation = install()
        runner.submit(installation, {"text": "안녕"})
        [run_id] = runner.run_pending(installation)
        return run_id

    return _start


def approve(runner, run_id):
    return runner.decide(run_id, approved=True, by="user-1")


def undo_log(session, run_id):
    rows = session.scalars(
        select(Audit.detail)
        .where(Audit.run_id == run_id, Audit.event == "undo")
        .order_by(Audit.id)
    )
    return [(row["action"], row["undone"], row["error"]) for row in rows]


statuses_after = (S.COMPENSATING, S.COMPENSATED)


def test_manual_required_has_the_failing_node(session, runner, agent, start):
    agent.fail = {("do", "b"): ResultUnknownError}
    run_id = start()

    assert approve(runner, run_id) == S.MANUAL_REQUIRED
    node = session.scalar(
        select(Audit.node).where(
            Audit.run_id == run_id, Audit.to_status == S.MANUAL_REQUIRED
        )
    )
    assert node == "execute"


def test_second_rejected_removes_the_first(session, runner, agent, start):
    agent.fail = {("do", "b"): RejectedError}
    run_id = start()

    assert approve(runner, run_id) == S.COMPENSATED
    assert agent.external == {}
    run = store.get_run(session, run_id)
    assert run.external_ids == {"tool.a:a": "id-a"}  # 기록은 지우지 않는다
    assert run.errors == ["RejectedError"]
    assert undo_log(session, run_id) == [("tool.a", True, None)]
    statuses = session.scalars(
        select(Audit.to_status)
        .where(Audit.run_id == run_id, Audit.event == "status")
        .order_by(Audit.id)
    )
    assert list(statuses)[-3:] == [S.EXECUTING, S.COMPENSATING, S.COMPENSATED]
    failed_at = session.scalars(
        select(Audit.node)
        .where(Audit.run_id == run_id, Audit.to_status.in_(list(statuses_after)))
        .order_by(Audit.id)
    )
    assert list(failed_at) == ["execute", "execute"]


def test_undo_runs_backwards(runner, agent, start):
    agent.calls = [["a", "b", "c"]]
    agent.fail = {("do", "c"): RejectedError}

    assert approve(runner, start()) == S.COMPENSATED
    assert agent.undone == ["b", "a"]


def test_earlier_execute_call_is_undone_too(runner, agent, start):
    agent.calls = [["a"], ["b"]]
    agent.fail = {("find", "b"): LookupUnavailable}

    assert approve(runner, start()) == S.COMPENSATED
    assert agent.external == {}


@pytest.mark.parametrize("what", ["undo", "verify_after_undo", "still_there"])
def test_one_failed_undo_does_not_stop_the_rest(
    monkeypatch, session, runner, agent, start, what
):
    agent.calls = [["a", "b", "c"]]
    agent.fail = {("do", "c"): RejectedError}
    if what == "undo":
        agent.fail[("undo", "b")] = ResultUnknownError
        agent.sticky = {"b"}
    elif what == "still_there":
        agent.sticky = {"b"}
    else:
        # 마지막 확인은 a, b를 만든 뒤라서 되돌릴 때만 조회가 안 되게 한다
        original = agent.actions

        def actions(ctx):
            made = original(ctx)

            def undo(external_id):
                agent.fail[("verify", "b")] = LookupUnavailable

            made["tool.b"].undo = undo
            return made

        monkeypatch.setattr(agent, "actions", actions)
    run_id = start()

    assert approve(runner, run_id) == S.MANUAL_REQUIRED
    assert "id-a" not in agent.external
    error = {
        "undo": "ResultUnknownError",
        "verify_after_undo": "LookupUnavailable",
        "still_there": None,
    }[what]
    assert undo_log(session, run_id) == [
        ("tool.b", False, error),
        ("tool.a", True, None),
    ]


def test_undo_error_but_gone_counts_as_undone(runner, agent, start):
    agent.fail = {("do", "b"): RejectedError}
    original = agent.actions

    def actions(ctx):
        made = original(ctx)

        def undo(external_id):
            del agent.external[external_id]
            raise ResultUnknownError(SECRET)  # 지워졌는데 답이 끊겼다

        made["tool.a"].undo = undo
        return made

    agent.actions = actions

    assert approve(runner, start()) == S.COMPENSATED


@pytest.mark.parametrize(
    "fail",
    [
        {("do", "b"): ResultUnknownError},
        {("do", "b"): LookupUnavailable},  # 보낸 뒤 조회가 안 된 것
        {("do", "b"): RuntimeError},
        {("verify", "b"): LookupUnavailable},  # 마지막 확인
    ],
)
def test_unknown_result_removes_nothing(runner, agent, start, fail):
    agent.fail = fail

    assert approve(runner, start()) == S.MANUAL_REQUIRED
    assert agent.undone == []
    assert "id-a" in agent.external


def test_unknown_stays_unknown_even_if_agent_goes_on(monkeypatch, runner, agent, start):
    agent.fail = {("do", "a"): ResultUnknownError, ("do", "b"): RejectedError}
    build = agent.build_graph

    def swallow(ctx):
        real = ctx.execute

        def execute(steps):
            try:
                return real(steps)
            except ResultUnknownError:
                return {}

        ctx.execute = execute
        return build(ctx)

    monkeypatch.setattr(agent, "build_graph", swallow)
    agent.calls = [["a"], ["b"]]

    assert approve(runner, start()) == S.MANUAL_REQUIRED


@pytest.mark.parametrize(
    "fail",
    [
        {("find", "a"): LookupUnavailable},
        {("actions", ""): KeyError},
        {("do", "a"): RejectedError},
    ],
)
def test_nothing_made_is_failed(runner, agent, start, fail):
    agent.fail = fail

    assert approve(runner, start()) == S.FAILED
    assert agent.external == {}


def test_id_is_kept_when_saving_fails(monkeypatch, session, runner, agent, start):
    real = store.save_external_id
    failed = []

    def once(*args):
        if not failed:
            failed.append(True)
            raise OSError
        real(*args)

    monkeypatch.setattr(store, "save_external_id", once)
    run_id = start()

    assert approve(runner, run_id) == S.MANUAL_REQUIRED
    assert agent.undone == []
    assert store.get_run(session, run_id).external_ids == {"tool.a:a": "id-a"}


def test_audit_failure_does_not_stop_undo(monkeypatch, runner, agent, start):
    agent.calls = [["a", "b", "c"]]
    agent.fail = {("do", "c"): RejectedError}

    def broken(*args):
        raise OSError

    monkeypatch.setattr(store, "record_undo", broken)

    assert approve(runner, start()) == S.COMPENSATED
    assert agent.external == {}


def test_records_do_not_contain_input_or_messages(session, runner, agent, start):
    agent.calls = [["a", "b", "c"]]
    agent.fail = {("do", "c"): RejectedError, ("undo", "a"): RejectedError}
    run_id = start()
    approve(runner, run_id)

    audit = session.execute(select(Audit.__table__).where(Audit.run_id == run_id))
    run = store.get_run(session, run_id)
    assert SECRET not in str(audit.all()) + str(run.errors)


def make_idle(session, run_id, status, minutes):
    session.execute(
        update(Run)
        .where(Run.id == run_id)
        .values(status=status, updated_at=func.now() - timedelta(minutes=minutes))
    )


@pytest.mark.parametrize(
    ("now", "after"),
    [
        (S.RECEIVED, S.FAILED),
        (S.VALIDATED, S.FAILED),
        (S.PLANNED, S.FAILED),
        (S.EXECUTING, S.MANUAL_REQUIRED),
        (S.COMPENSATING, S.MANUAL_REQUIRED),
        (S.WAITING_APPROVAL, S.WAITING_APPROVAL),  # 사람을 기다리는 중이다
        (S.SUCCEEDED, S.SUCCEEDED),
    ],
)
def test_stale_runs_are_closed(session, runner, agent, start, now, after):
    run_id = start()
    make_idle(session, run_id, now, 11)

    assert runner.close_stale() == ([run_id] if now != after else [])
    assert store.get_run(session, run_id).status == after
    assert agent.external == {}  # 이어서 실행하지 않는다


def test_recent_run_is_left_alone(session, runner, start):
    run_id = start()
    make_idle(session, run_id, S.EXECUTING, 9)

    assert runner.close_stale() == []
    assert store.get_run(session, run_id).status == S.EXECUTING


def test_touched_after_search_is_left_alone(monkeypatch, session, runner, start):
    run_id = start()
    make_idle(session, run_id, S.EXECUTING, 1)  # 찾은 뒤에 다른 서버가 손댔다
    monkeypatch.setattr(store, "find_idle_runs", lambda *a: [(run_id, S.EXECUTING)])

    assert runner.close_stale() == []
    assert store.get_run(session, run_id).status == S.EXECUTING
    with pytest.raises(InvalidTransition):
        store.set_status(
            session, run_id, S.EXECUTING, S.MANUAL_REQUIRED, idle=timedelta(minutes=10)
        )


@pytest.mark.parametrize("fail", [{}, {("do", "b"): RejectedError}])
def test_run_closed_elsewhere_keeps_that_status(session, runner, agent, start, fail):
    agent.fail = dict(fail)
    run_id = start()
    original = agent.actions

    def actions(ctx):
        made = original(ctx)
        do = made["tool.a"].do

        def closed_meanwhile(data, marker):
            external_id = do(data, marker)
            store.set_status(session, run_id, S.EXECUTING, S.MANUAL_REQUIRED)
            return external_id

        made["tool.a"].do = closed_meanwhile
        return made

    agent.actions = actions

    assert approve(runner, run_id) == S.MANUAL_REQUIRED
    # 사람에게 넘어간 뒤에는 지우지도, 더 만들지도 않는다
    assert agent.undone == []
    assert agent.external == {"id-a": "a"}


def test_closed_while_undoing_stops_undo(session, runner, agent, start):
    agent.calls = [["a", "b", "c"]]
    agent.fail = {("do", "c"): RejectedError}
    run_id = start()
    original = agent.actions

    def actions(ctx):
        made = original(ctx)
        undo = made["tool.b"].undo

        def closed_meanwhile(external_id):
            undo(external_id)
            make_idle(session, run_id, S.COMPENSATING, 11)
            assert runner.close_stale() == [run_id]
            session.execute(  # 기록이 끝난 실행의 시각을 바꾸는지 보려고 옛날로 돌린다
                update(Run)
                .where(Run.id == run_id)
                .values(updated_at=func.now() - timedelta(hours=1))
            )

        made["tool.b"].undo = closed_meanwhile
        return made

    agent.actions = actions

    assert approve(runner, run_id) == S.MANUAL_REQUIRED
    assert agent.undone == ["b"]
    assert agent.external == {"id-a": "a"}
    assert undo_log(session, run_id) == [("tool.b", True, None)]
    age = session.scalar(select(func.now() - Run.updated_at).where(Run.id == run_id))
    assert age == timedelta(hours=1)


def tool_log(session, run_id):
    rows = session.scalars(
        select(Audit.detail)
        .where(Audit.run_id == run_id, Audit.event == "tool")
        .order_by(Audit.id)
    )
    return list(rows)


def test_every_tool_call_is_recorded(session, runner, agent, start):
    agent.fail = {("do", "b"): RejectedError}
    run_id = start()
    approve(runner, run_id)

    rows = tool_log(session, run_id)
    keys = ("action", "item", "stage", "result", "external_id", "error")
    assert [tuple(row[k] for k in keys) for row in rows] == [
        ("tool.a", "a", "find_existing", "none", None, None),
        ("tool.a", "a", "do", "ok", "id-a", None),
        ("tool.b", "b", "find_existing", "none", None, None),
        ("tool.b", "b", "do", "error", None, "RejectedError"),
        ("tool.a", "a", "undo", "ok", "id-a", None),
        ("tool.a", "a", "verify_undo", "absent", "id-a", None),
    ]
    assert all(
        set(row) == {*keys, "ms", "retries", "read_retries"} and row["ms"] >= 0
        for row in rows
    )
    assert SECRET not in str(rows)


@pytest.mark.parametrize(
    ("fail", "status"),
    [
        ({}, S.SUCCEEDED),
        ({("do", "b"): RejectedError}, S.COMPENSATED),
        ({("do", "b"): ResultUnknownError}, S.MANUAL_REQUIRED),
    ],
)
def test_tool_record_failure_changes_nothing(
    monkeypatch, runner, agent, start, fail, status
):
    def broken(*args):
        raise OSError

    monkeypatch.setattr(store, "record_tool", broken)
    agent.fail = fail
    original, writes = agent.actions, []

    def actions(ctx):
        made = original(ctx)
        for name, action in made.items():
            do = action.do
            action.do = lambda *a, do=do, name=name: (writes.append(name), do(*a))[1]
        return made

    agent.actions = actions

    assert approve(runner, start()) == status
    assert writes == ["tool.a", "tool.b"]  # 한 번씩만
