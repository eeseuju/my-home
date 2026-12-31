"""캘린더·Todoist 연결이 없는 글로브: 일정과 할 일을 우리 DB에 둔다. 결정 26번"""

from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from globee.adapters.google_calendar import _event
from globee.adapters.local_calendar import LocalCalendar
from globee.agents.calendar import CalendarAgent
from globee.agents.calendar.schema import SEOUL
from globee.agents.forge import ForgeAgent, store
from globee.agents.forge.models import ForgeTodo
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.contract import RejectedError
from globee.core.models import LocalEvent, Run, Workspace
from globee.core.runner import Runner

START = datetime.fromisoformat("2027-01-05T19:00:00+09:00")
END = START + timedelta(hours=1)


@pytest.fixture
def db(session):
    return lambda: nullcontext(session)


def calendar(session):
    workspace = Workspace(owner_user_id="stranger", name="남")
    session.add(workspace)
    session.flush()
    return LocalCalendar(lambda: nullcontext(session), workspace.id)


def event(title, start, end):
    return {"title": title, "start": start.isoformat(), "end": end.isoformat()}


def test_event_is_kept_updated_restored_and_deleted(session, db):
    mine, other = calendar(session), calendar(session)
    event_id = mine.create(event("민지", START, END), "m1")

    assert mine.find("m1") == event_id
    assert [e.title for e in mine.events(START, END)] == ["민지"]
    assert mine.busy(START, END) and not other.busy(START, END)
    assert other.event(event_id) is None

    change = event("민지2", END, END + timedelta(hours=1))
    changed = mine.update({**change, "event_id": event_id}, "m2")
    assert mine.is_updated(changed) and mine.event(event_id).title == "민지2"
    mine.restore(changed)
    assert mine.event(event_id).start == START

    mine.delete(event_id)
    mine.delete(event_id)  # 두 번 되돌려도 괜찮다
    assert mine.events(START, END) == []
    assert session.scalar(select(func.count()).select_from(LocalEvent)) == 0


def test_same_request_saved_twice_at_once_is_one_event(session, db, monkeypatch):
    mine = calendar(session)
    monkeypatch.setattr(mine, "event", lambda external_id: None)  # 서로 못 본 상태
    first = mine.create(event("민지", START, END), "m1")

    assert mine.create(event("민지", START, END), "m1") == first
    assert len(mine.events(START, END)) == 1


def test_overlap_is_refused(session, db):
    mine = calendar(session)
    mine.create(event("민지", START, END), "m1")
    with pytest.raises(RejectedError):
        mine.create(event("다른 것", START, END), "m2")


def test_local_todo_keeps_due_is_checked_and_purged_after_7_days(session, db, install):
    installation = str(install(agent="forge"))
    scope = lambda: nullcontext(session)  # noqa: E731
    action = store.local_todo_action(installation, scope)
    done = action.do({"title": "끝낸 것", "due": START.isoformat()}, "m1")
    action.do({"title": "남은 것", "due": START.isoformat()}, "m2")
    gone = action.do({"title": "되돌린 것", "due": START.isoformat()}, "m3")
    action.undo(gone)

    assert store.check_todo(installation, UUID(done), True, scope)
    assert not store.check_todo(installation, uuid4(), True, scope)
    listed = store.list_todos(installation, scope)
    assert {t["title"]: t["done"] for t in listed} == {
        "끝낸 것": True,
        "남은 것": False,
    }
    assert all(t["due"].startswith("2027-01-05T19:00") for t in listed)

    session.query(ForgeTodo).update({ForgeTodo.created_at: START})
    store.purge(installation, scope)  # 방금 체크한 것은 남는다
    assert len(store.list_todos(installation, scope)) == 2
    session.query(ForgeTodo).filter(ForgeTodo.done_at.is_not(None)).update(
        {ForgeTodo.done_at: func.now() - timedelta(days=8)}
    )
    store.purge(installation, scope)
    assert [t["title"] for t in store.list_todos(installation, scope)] == ["남은 것"]


def client_for(runner, user):
    token = "t" * 32
    api = TestClient(create_app(runner, fixed_token(token, user)))
    api.headers["Authorization"] = f"Bearer {token}"
    return api


def test_approval_says_saved_in_app_and_erase_removes_it(session, db, install):
    installation = install(agent="calendar")
    runner = Runner([CalendarAgent(db=db)], db=db)
    start = datetime.now(START.tzinfo) + timedelta(days=3)
    payload = {
        "kind": "create",
        "source": "organizer",
        "title": "약속",
        "start": start.isoformat(),
        "end": (start + timedelta(hours=1)).isoformat(),
    }
    runner.submit(installation, payload)
    runner.run_pending(installation)
    run = session.scalars(select(Run)).one()
    api = client_for(runner, "user-1")
    ws = session.scalars(select(Workspace.id)).one()

    done = api.post(f"/approvals/{run.id}/decision", json={"approved": True}).json()

    assert done["status"] == "SUCCEEDED" and done["message"] == "앱에 저장했어요"
    assert [row.title for row in session.scalars(select(LocalEvent))] == ["약속"]
    other = calendar(session)
    other.create(event("남의 것", START, END), "m1")
    assert api.delete(f"/workspaces/{ws}/agents/calendar/data").status_code == 204
    assert [row.title for row in session.scalars(select(LocalEvent))] == ["남의 것"]


def test_event_list_has_end_times_and_is_only_for_the_owner(session, db, install):
    install(agent="calendar")
    api = client_for(Runner([CalendarAgent(db=db)], db=db), "user-1")
    ws = session.scalars(select(Workspace.id)).one()
    start = (datetime.now(START.tzinfo) + timedelta(days=3)).replace(microsecond=0)
    end = start + timedelta(hours=1)
    LocalCalendar(db, ws).create(
        {"title": "약속", "start": start.isoformat(), "end": end.isoformat()}
        | {"description": "비밀 설명"},
        "m1",
    )
    path = f"/workspaces/{ws}/agents/calendar/view"

    [shown] = api.get(path).json()["events"]

    assert shown == {
        "title": "약속",
        "start": start.astimezone(SEOUL).isoformat(),
        "end": end.astimezone(SEOUL).isoformat(),
        "all_day": False,
    }
    stranger = client_for(Runner([CalendarAgent(db=db)], db=db), "user-2")
    assert stranger.get(path).status_code == 403


def test_event_list_is_in_seoul_time_even_if_the_calendar_answers_in_utc():
    timed = {"dateTime": "2027-01-05T15:30:00Z"}, {"dateTime": "2027-01-05T16:30:00Z"}
    whole = {"date": "2027-01-07"}, {"date": "2027-01-08"}
    found = [
        _event({"id": str(i), "start": s, "end": e})
        for i, (s, e) in enumerate([timed, whole])
    ]
    agent = CalendarAgent()
    agent.calendar = lambda: SimpleNamespace(events=lambda start, end: found)

    shown = agent.view(None, {})["events"]

    assert [(x["start"], x["end"]) for x in shown] == [
        ("2027-01-06T00:30:00+09:00", "2027-01-06T01:30:00+09:00"),
        ("2027-01-07T00:00:00+09:00", "2027-01-08T00:00:00+09:00"),  # 날짜가 안 밀린다
    ]


def test_todo_api_lists_and_checks_only_my_globe(session, db, install):
    installation = install(agent="forge")
    runner = Runner([ForgeAgent(db=db)], db=db)
    action = store.local_todo_action(str(installation), lambda: nullcontext(session))
    todo_id = action.do({"title": "할 것", "due": START.isoformat()}, "m1")
    ws = session.scalars(select(Workspace.id)).one()
    url = f"/workspaces/{ws}/agents/forge/todos"
    api, stranger = client_for(runner, "user-1"), client_for(runner, "user-2")

    assert stranger.get(url).status_code == 403
    assert stranger.patch(f"{url}/{todo_id}", json={"done": True}).status_code == 403
    assert api.patch(f"{url}/{uuid4()}", json={"done": True}).status_code == 404
    assert api.patch(f"{url}/{todo_id}", json={"done": True}).status_code == 204
    assert [(t["title"], t["done"]) for t in api.get(url).json()] == [("할 것", True)]
    assert api.delete(f"/workspaces/{ws}/agents/forge/data").status_code == 204
    assert session.scalars(select(ForgeTodo)).all() == []
