"""친밀도: 같은 일로 두 번 오르지 않고, 오래 쉬면 떨어진다."""

import threading
import time
from contextlib import nullcontext
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from globee.agents.dog import DogConfig
from globee.agents.forge import ForgeAgent, ForgeConfig
from globee.core import store
from globee.core.affinity import SEOUL, score
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.models import AffinityEvent, AgentInstallation, Workspace
from globee.core.runner import Runner
from globee.core.states import RunStatus
from tests.core.test_scheduler import real_db, together  # noqa: F401
from tests.fake_agent import FakeAgent

TOKEN = "t" * 32
NOW = datetime(2027, 3, 31, 12, tzinfo=SEOUL)
DROPS = ((3, 5), (7, 10))  # 떨어지게 켠 설정


def ago(days):
    return NOW - timedelta(days=days)


@pytest.mark.parametrize(
    ("rested", "left"),
    [(0, 50), (2, 50), (3, 45), (6, 30), (7, 20), (8, 10), (30, 0)],
)
def test_score_drops_after_rest(rested, left):
    events = [(ago(rested + n), 10) for n in (4, 3, 2, 1, 0)]
    assert score(events, NOW, DROPS) == left


def test_old_rest_is_not_given_back():
    # 10점, 7일 쉼(-30, 0 아래로는 안 감), 다시 10점
    assert score([(ago(7), 10), (ago(0), 10)], NOW, DROPS) == 10
    assert score([(ago(1), 10), (ago(0), 10)], NOW, DROPS) == 20


def test_score_has_a_top_and_decay_can_be_off():
    events = [(ago(100), 10)] * 15
    assert score(events, NOW) == 100  # 기본은 안 떨어진다
    assert score(events, NOW, DROPS) == 0


def test_days_are_seoul_days():
    late = datetime(2027, 3, 28, 23, 59, tzinfo=SEOUL)
    early = datetime(2027, 3, 31, 0, 1, tzinfo=SEOUL)
    assert score([(late, 10)], early, DROPS) == 5  # 시간은 이틀이지만 날짜는 3일째


@pytest.fixture
def runner(session):
    return Runner([FakeAgent()], db=lambda: nullcontext(session))


@pytest.mark.parametrize(("approved", "count"), [(True, 1), (False, 0)])
def test_only_approving_a_card_earns(session, runner, install, approved, count):
    installation = install()
    runner.submit(installation, {"text": "안녕"})
    [run_id] = store.waiting_runs(session, installation)

    runner.decide(run_id, approved, "user-1")

    events = session.query(AffinityEvent).all()
    assert [(e.reason, e.points, e.dedup_key) for e in events] == [
        ("answer", 10, f"answer:{run_id}")
    ] * count


def test_agent_list_shows_score_once_per_key(session, runner, install):
    installation = install()
    for _ in range(2):
        runner._load(installation)[1].earn("write", "write:2027-03-31")
    workspace = session.get_one(AgentInstallation, installation).workspace_id
    client = TestClient(
        create_app(runner, fixed_token(TOKEN, "user-1")),
        headers={"Authorization": f"Bearer {TOKEN}"},
    )

    [shown] = client.get(f"/workspaces/{workspace}/agents").json()

    assert shown["affinity"]["score"] == 10
    assert shown["affinity"]["last_active_at"]


def client_for(runner, user="user-1"):
    return TestClient(
        create_app(runner, fixed_token(TOKEN, user)),
        headers={"Authorization": f"Bearer {TOKEN}"},
        raise_server_exceptions=False,
    )


def test_work_gives_a_snack_once_and_snack_raises_score(session, runner, install):
    installation = install()
    workspace = session.get_one(AgentInstallation, installation).workspace_id
    ws, client = f"/workspaces/{workspace}", client_for(runner)
    empty = client.post(f"{ws}/agents/fake/snack")
    assert (empty.status_code, empty.json()["code"]) == (409, "NO_SNACK")

    earn = runner._load(installation)[1].earn
    earn("write", "a")
    earn("write", "a")  # 같은 일로는 간식도 한 번
    assert client.get(f"{ws}/snacks").json() == {"snacks": 1}

    # 점수는 보낸 값이 아니라 서버가 정한다
    given = client.post(f"{ws}/agents/fake/snack", json={"points": 99}).json()

    assert (given["affinity"]["score"], given["snacks"]) == (20, 0)
    assert given["affinity"]["together"] == 1  # 간식은 함께한 횟수가 아니다
    assert client.post(f"{ws}/agents/fake/snack").status_code == 409
    other = client_for(runner, "user-2")
    assert other.get(f"{ws}/snacks").status_code == 403
    assert other.post(f"{ws}/agents/fake/snack").status_code == 403


def test_full_score_keeps_the_snack(session, runner, install):
    installation = install()
    workspace = session.get_one(AgentInstallation, installation).workspace_id
    earn = runner._load(installation)[1].earn
    for number in range(10):
        earn("write", str(number))

    response = client_for(runner).post(f"/workspaces/{workspace}/agents/fake/snack")

    assert response.json()["code"] == "AFFINITY_FULL"
    assert store.count_snacks(session, workspace) == 10


def test_snack_day_is_not_a_rest_day():
    assert score([(ago(6), 10), (ago(0), 10)], NOW, DROPS) == 10
    assert score([(ago(6), 10), (ago(4), 10), (ago(0), 10)], NOW, DROPS) == 20


def test_two_snacks_at_once_never_go_below_zero(real_db):  # noqa: F811
    sessions, installation = real_db
    with sessions.begin() as session:
        workspace = session.get_one(AgentInstallation, installation).workspace_id
        store.add_affinity(session, installation, "write", "a", 10)
    start, results = threading.Barrier(2), []

    def give():
        start.wait(10)
        with sessions.begin() as session:
            results.append(store.give_snack(session, workspace, installation, 10))

    assert together(give, give) == [None, None]
    assert sorted(results) == [False, True]
    with sessions.begin() as session:
        assert store.count_snacks(session, workspace) == 0


def test_failing_to_earn_does_not_stop_the_work(runner, install, monkeypatch, caplog):
    def fail(*args):
        raise OSError("비밀 내용")

    monkeypatch.setattr(store, "add_affinity", fail)
    runner._load(install())[1].earn("write", "k")
    assert "OSError" in caplog.text and "비밀 내용" not in caplog.text


def test_lookup_error_while_earning_does_not_stop_the_run(
    session, runner, install, monkeypatch
):
    installation = install()
    runner.submit(installation, {"text": "안녕"})
    [run_id] = store.waiting_runs(session, installation)
    save, find = store.save_decision, store.get_installation
    broken = []

    def save_then_break(*args):
        found = save(*args)
        broken.append(True)
        return found

    def fail_once(*args):
        if broken:
            broken.clear()
            raise OSError("DB 오류")
        return find(*args)

    monkeypatch.setattr(store, "save_decision", save_then_break)
    monkeypatch.setattr(store, "get_installation", fail_once)

    assert runner.decide(run_id, True, "user-1") == RunStatus.SUCCEEDED


def test_two_clicks_at_90_use_one_snack(real_db, monkeypatch):  # noqa: F811
    sessions, installation = real_db
    with sessions.begin() as session:
        row = session.get_one(AgentInstallation, installation)
        workspace, agent = row.workspace_id, row.agent
        owner = session.get_one(Workspace, workspace).owner_user_id
        for number in range(9):
            store.add_affinity(session, installation, "write", str(number), 10)
    runner = Runner([FakeAgent()], db=sessions.begin)
    read = runner.affinity

    def slow(found):  # 두 요청이 겹치게 점수를 읽은 뒤 잠깐 멈춘다
        shown = read(found)
        time.sleep(0.3)
        return shown

    monkeypatch.setattr(runner, "affinity", slow)
    client = client_for(runner, owner)
    url = f"/workspaces/{workspace}/agents/{agent}/snack"
    codes = []

    def give():
        codes.append(client.post(url).status_code)

    assert together(give, give) == [None, None]
    assert sorted(codes) == [200, 409]
    with sessions.begin() as session:
        assert store.count_snacks(session, workspace) == 8


def test_work_waits_while_a_snack_is_being_given(real_db, monkeypatch):  # noqa: F811
    sessions, installation = real_db
    with sessions.begin() as session:
        row = session.get_one(AgentInstallation, installation)
        workspace, agent = row.workspace_id, row.agent
        owner = session.get_one(Workspace, workspace).owner_user_id
        for number in range(9):
            store.add_affinity(session, installation, "write", str(number), 10)
    runner = Runner([FakeAgent()], db=sessions.begin)
    read, waited = runner.affinity, []
    work = threading.Thread(target=runner._earn, args=(installation, "write", "new"))

    def finish_work_meanwhile(found):  # 점수를 본 직후에 일이 끝난다
        shown = read(found)
        if not waited:
            work.start()
            work.join(0.5)
            waited.append(work.is_alive())
        return shown

    monkeypatch.setattr(runner, "affinity", finish_work_meanwhile)
    client = client_for(runner, owner)

    given = client.post(f"/workspaces/{workspace}/agents/{agent}/snack")
    work.join(10)

    assert given.status_code == 200 and waited == [True]  # 간식이 끝날 때까지 기다린다
    with sessions.begin() as session:
        assert len(store.list_affinity(session, installation)) == 11


def test_owner_changes_points_and_decay(session, runner, install):
    installation = install()
    workspace = session.get_one(AgentInstallation, installation).workspace_id
    client = client_for(runner)
    url = f"/workspaces/{workspace}/agents/fake"
    earn = runner._load(installation)[1].earn
    earn("write", "a")
    session.query(AffinityEvent).update({"at": datetime.now(SEOUL) - timedelta(4)})

    def shown():
        return client.patch(url, json={}).json()["affinity"]["score"]

    assert shown() == 10  # 기본은 안 떨어진다
    on = {"affinity_first_loss": 5, "affinity_second_loss": 10}
    assert client.patch(url, json={"config": on}).status_code == 200
    assert shown() == 0  # 3, 4일째에 5씩 깎였다
    off = {"affinity_first_loss": 0, "affinity_second_loss": 0, "affinity_points": 30}
    assert client.patch(url, json={"config": off}).status_code == 200
    assert shown() == 10  # 떨어지는 것은 지난 기록도 새 값으로, 오른 점수는 그대로
    earn("write", "b")
    assert shown() == 40
    assert client.post(f"{url}/snack").json()["affinity"]["score"] == 70


@pytest.mark.parametrize(
    "config",
    [
        {"affinity_points": 0},
        {"affinity_points": 101},
        {"affinity_first_day": 0},
        {"affinity_second_day": 61},
        {"affinity_first_loss": -1},
        {"affinity_second_loss": 101},
        {"affinity_first_day": 7},  # 둘째 단계가 뒤여야 한다
    ],
)
def test_wrong_affinity_setting_is_refused(session, runner, install, config):
    installation = install()
    workspace = session.get_one(AgentInstallation, installation).workspace_id
    url = f"/workspaces/{workspace}/agents/fake"
    response = client_for(runner).patch(url, json={"config": config})
    assert response.status_code == 422


@pytest.mark.parametrize("model", [DogConfig, ForgeConfig])
def test_agent_defaults_keep_the_ranges(model):
    with pytest.raises(ValueError):
        model(affinity_first_day=0)
    with pytest.raises(ValueError):
        model(affinity_first_loss=101)


def test_broken_saved_setting_keeps_the_agent_default(session):
    runner = Runner([ForgeAgent()], db=lambda: nullcontext(session))
    row = AgentInstallation(agent="forge", config={"affinity_points": 999})
    assert runner.affinity_rule(row).affinity_first_loss == 0  # 제련소는 안 깎는다
