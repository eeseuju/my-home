"""같은 매물을 다시 넣기와 다시 검사하기. LLM, 공공데이터, 캘린더는 가짜다."""

# ruff: noqa: F811  (가져온 fixture를 인자 이름으로 쓴다)
from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient

from globee.bot.desk import Desk
from globee.core import words
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.errors import InvalidInput
from globee.core.models import Outbox, Workspace
from globee.core.states import RunStatus as S
from globee.core.store import get_run

from .test_dog import (  # noqa: F401  (fixture)
    TEXT,
    calendar,
    installation,
    openai,
    runner,
    todo,
)

TOKEN = "t" * 32


@pytest.fixture
def live(runner):
    runner.agents["dog"].run_on_accept = True
    return runner


def submit(runner, installation):
    found = runner.existing(installation, {"text": TEXT})
    return runner.submit(installation, {"text": TEXT}), found


def recheck(runner, installation, listing):
    return runner.submit(installation, {"listing": listing, "action": "recheck"})


def only_waiting(session, runner, installation):
    run_id = runner.existing(installation, {"text": TEXT})["run_id"]
    assert get_run(session, run_id).status == S.WAITING_APPROVAL
    return run_id


@pytest.mark.parametrize("approved", [True, False])
def test_resubmit_shows_record_and_recheck_never_registers_twice(
    session,
    live,
    installation,
    calendar,
    todo,
    approved,
):
    listing, found = submit(live, installation)
    assert found is None
    first = only_waiting(session, live, installation)
    _, waiting = submit(live, installation)
    assert (waiting["status"], waiting["can_recheck"]) == (S.WAITING_APPROVAL, False)
    with pytest.raises(InvalidInput):
        recheck(live, installation, listing)

    live.decide(get_run(session, first).id, approved=approved, by="user-1")
    made = (len(calendar.events), len(todo.tasks))
    _, done = submit(live, installation)
    assert (done["run_id"], done["can_recheck"]) == (first, True)
    assert done["notice"] and done["checked_at"] and done["result"]
    assert (len(calendar.events), len(todo.tasks)) == made
    [record] = live.agents["dog"].records(live._load(installation)[1])
    assert record.recheck == done["notice"]

    recheck(live, installation, listing)
    _, again = submit(live, installation)
    second = get_run(session, again["run_id"])
    assert again["run_id"] != first and second.attempt == 2
    assert (len(calendar.events), len(todo.tasks)) == made
    assert get_run(session, first).status == (S.SUCCEEDED if approved else S.REJECTED)
    if not approved:  # 거절했던 매물은 다시 승인 카드
        assert second.status == S.WAITING_APPROVAL
        return
    assert (second.status, again["can_recheck"]) == (S.SKIPPED, True)
    assert again["result"]
    said = session.query(Outbox).filter_by(run_id=second.id).one().payload
    assert "새 결과" in said["skip_reason"]
    recheck(live, installation, listing)  # 몇 번이든 결과만 새로 남긴다
    _, third = submit(live, installation)
    assert (third["status"], get_run(session, third["run_id"]).attempt) == (
        S.SKIPPED,
        3,
    )
    assert (len(calendar.events), len(todo.tasks)) == made
    [record] = live.agents["dog"].records(live._load(installation)[1])
    assert record.recheck


def test_expired_is_checked_again(session, live, installation):
    submit(live, installation)
    first = only_waiting(session, live, installation)
    get_run(session, first).status = S.EXPIRED
    session.flush()
    _, found = submit(live, installation)
    assert found is None
    assert only_waiting(session, live, installation) != first


def test_listing_stays_when_the_run_breaks(
    live,
    installation,
    monkeypatch,
):
    def broken(*args):
        raise RuntimeError

    with monkeypatch.context() as patched:
        patched.setattr(live, "run_pending", broken)
        listing, _ = submit(live, installation)
    assert listing and len(live.run_pending(installation)) == 1


def test_api_and_discord_tell_the_record(
    session,
    live,
    installation,
):
    ws = session.query(Workspace).one().id
    desk = Desk(live, ws, db=lambda: nullcontext(session))
    assert desk.submit("dog", {"text": TEXT}) == words.ACCEPTED
    assert "카드를 확인해" in desk.submit("dog", {"text": TEXT})
    live.decide(
        get_run(session, only_waiting(session, live, installation)).id,
        approved=False,
        by="user-1",
    )
    assert "다시 검사하기" in desk.submit("dog", {"text": TEXT})

    client = TestClient(
        create_app(live, fixed_token(TOKEN, "user-1")),
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    url = f"/workspaces/{ws}/agents/dog/trigger"
    body = client.post(url, json={"text": TEXT}).json()
    assert body["existing"]["status"] == "REJECTED"
    again = {"listing": body["accepted_id"], "action": "recheck"}
    assert client.post(url, json=again).json() == {"accepted_id": body["accepted_id"]}
    assert client.post(url, json=again).status_code == 422


def test_chat_does_not_prefix_the_old_record_with_the_job(session, live, installation):
    ws = session.query(Workspace).one().id

    class Picks:
        def extract(self, instructions, text, schema, check=None):
            return schema(job=1, several=False)

    desk = Desk(live, ws, db=lambda: nullcontext(session), llm=Picks)
    assert desk.chat(TEXT).startswith(words.ACCEPTED)
    said = desk.chat(TEXT)
    assert said.startswith("📂") and "검사하기" not in said  # 작업 이름이 없다
