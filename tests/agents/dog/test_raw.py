"""매물 원문: 암호화해 저장하고 7일 뒤 비운다. 읽은 값으로는 다시 검사할 수 있다."""

# ruff: noqa: F811  (test_dog.py의 fixture를 가져다 쓴다)

from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from globee.agents.dog.models import DogAsk, DogListing
from globee.agents.dog.raw import raw_text
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.models import Workspace
from globee.core.states import RunStatus as S
from globee.core.store import get_run

from .test_dog import (  # noqa: F401
    TEXT,
    calendar,
    installation,
    openai,
    runner,
    todo,
)


def _age(session, days=8):
    session.execute(
        update(DogListing).values(raw_saved_at=func.now() - timedelta(days=days))
    )


def _row(session, installation_id):
    session.expire_all()
    return session.scalars(
        select(DogListing).filter_by(installation_id=installation_id)
    ).one()


def _finish(runner, installation_id):
    runner.submit(installation_id, {"text": TEXT})
    [run_id] = runner.run_pending(installation_id)
    runner.decide(run_id, approved=False, by="user-1")


def test_only_ciphertext_is_stored(session, runner, installation):
    runner.submit(installation, {"text": TEXT})

    row = _row(session, installation)
    assert row.raw_text is None and TEXT.encode() not in row.raw_text_enc
    assert raw_text(row.raw_text_enc, row.raw_text) == TEXT


def test_old_raw_text_is_cleared_only_for_this_installation(
    session, runner, installation, install
):
    other = install("other", "dog")
    _finish(runner, installation)
    _finish(runner, other)
    _age(session)
    agent, ctx = runner._load(installation)

    agent.cleanup(ctx)

    assert _row(session, installation).raw_text_enc is None
    assert _row(session, other).raw_text_enc is not None
    assert session.scalars(select(DogAsk.info)).first()["deposit_manwon"]


def test_waiting_recent_and_plain_rows_are_kept(session, runner, installation):
    runner.submit(installation, {"text": TEXT})
    runner.run_pending(installation)
    agent, ctx = runner._load(installation)
    _age(session)
    agent.cleanup(ctx)  # 승인 대기
    assert _row(session, installation).raw_text_enc is not None

    session.execute(update(DogListing).values(raw_text="옛 글", raw_text_enc=None))
    agent.cleanup(ctx)  # 암호화 전의 글은 건드리지 않는다
    assert _row(session, installation).raw_text == "옛 글"


def test_retry_after_clearing_uses_read_values(session, runner, openai, installation):
    _finish(runner, installation)
    _age(session)
    agent, ctx = runner._load(installation)
    agent.cleanup(ctx)

    runner.submit(
        installation,
        {"action": "recheck", "listing": str(_row(session, installation).id)},
    )
    [run_id] = runner.run_pending(installation)

    assert get_run(session, run_id).status == S.WAITING_APPROVAL
    assert len(openai.sent) == 1


def test_sending_the_same_text_restores_it(session, runner, installation):
    _finish(runner, installation)
    session.execute(update(DogListing).values(raw_text_enc=None))

    runner.submit(installation, {"text": TEXT})

    assert _row(session, installation).raw_text_enc is not None


def test_cleared_unread_listing_fails(session, runner, openai, installation):
    runner.submit(installation, {"text": TEXT})
    session.execute(update(DogListing).values(raw_text_enc=None))

    [run_id] = runner.run_pending(installation)

    run = get_run(session, run_id)
    assert run.status == S.FAILED
    assert openai.sent == []


@pytest.mark.parametrize("key", ["", "wrong-secret-value"])
def test_missing_or_bad_key_is_a_422_not_a_500(
    session, runner, installation, monkeypatch, key
):
    monkeypatch.setenv("DOG_ENCRYPTION_KEY", key)
    ws = session.scalar(select(Workspace.id))
    client = TestClient(
        create_app(runner, fixed_token("t" * 32, "user-1")),
        headers={"Authorization": "Bearer " + "t" * 32},
    )

    response = client.post(f"/workspaces/{ws}/agents/dog/trigger", json={"text": TEXT})

    assert response.status_code == 422
    assert "암호화 키" in response.text and "wrong-secret" not in response.text
    assert session.scalar(select(func.count()).select_from(DogListing)) == 0


@pytest.mark.parametrize("key", [None, "other"])
def test_old_raw_text_is_cleared_after_the_key_changes_or_is_gone(
    session, runner, installation, monkeypatch, key
):
    _finish(runner, installation)
    _age(session)
    agent, ctx = runner._load(installation)
    if key is None:
        monkeypatch.delenv("DOG_ENCRYPTION_KEY")
    else:
        monkeypatch.setenv("DOG_ENCRYPTION_KEY", Fernet.generate_key().decode())
        session.execute(update(DogListing).values(key_id="old-key"))

    agent.cleanup(ctx)

    assert _row(session, installation).raw_text_enc is None
