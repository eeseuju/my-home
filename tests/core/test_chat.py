"""말로 시키기 API. LLM은 가짜다."""

from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient

from globee.core import quota, settings
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.chat import Pick
from globee.core.models import AgentInstallation
from globee.core.runner import Runner
from tests.fake_agent import FakeAgent

TOKEN = "t" * 32
SECRET = "비밀 내용"


class Llm:
    def __init__(self, job=1, several=False, error=None):
        self.pick, self.error = Pick(job=job, several=several), error

    def extract(self, instructions, text, schema, check=None):
        self.menu = instructions
        if self.error:
            raise self.error
        return self.pick


@pytest.fixture
def agent():
    agent = FakeAgent()
    agent.chat_jobs = {"메모 만들기": {"text": None}}
    return agent


@pytest.fixture
def send(session, agent, install):
    install()

    def _send(llm, text="장 봐 줘", user="user-1", enabled=True):
        row = session.query(AgentInstallation).one()
        row.enabled = enabled
        session.flush()
        runner = Runner([agent], db=lambda: nullcontext(session))
        app = create_app(runner, fixed_token(TOKEN, user), llm=llm and (lambda: llm))
        client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
        return client.post(f"/workspaces/{row.workspace_id}/chat", json={"text": text})

    return _send


def test_picked_job_is_submitted(send, agent):
    body = send(Llm(), "  우유 사기 ").json()
    assert (body["status"], body["agent"], body["job"]) == (
        "accepted",
        "fake",
        "메모 만들기",
    )
    assert [(i["id"], i["text"]) for i in agent.inbox] == [
        (body["accepted_id"], "우유 사기")
    ]


def test_sleeping_fairy_is_offered_but_not_submitted(send, agent):
    llm = Llm()
    body = send(llm, enabled=False).json()
    assert (body["status"], body["agent"]) == ("sleeping", "fake")
    assert "메모 만들기" in llm.menu and agent.inbox == []


@pytest.mark.parametrize(
    ("llm", "status"), [(Llm(job=0), "none"), (Llm(several=True), "several")]
)
def test_nothing_is_submitted(send, agent, llm, status):
    body = send(llm).json()
    assert body == {"status": status, "agent": None, "job": None, "accepted_id": None}
    assert agent.inbox == []


def test_only_the_owner(send, agent):
    assert send(Llm(), user="someone").status_code == 403
    assert agent.inbox == []


@pytest.mark.parametrize("text", ["   ", SECRET * 1000])
def test_length_limit_does_not_echo_text(send, text):
    response = send(Llm(), text)
    assert response.status_code == 422 and SECRET not in response.text


@pytest.mark.parametrize("llm", [None, Llm(error=RuntimeError(SECRET))])
def test_llm_failure_hides_text(send, agent, llm, caplog):
    response = send(llm, SECRET)
    assert response.status_code == 503 and agent.inbox == []
    assert SECRET not in response.text + caplog.text


def test_known_record_comes_with_the_answer(send, agent):
    record = {"run_id": "r", "status": "REJECTED"}
    agent.existing = lambda ctx, payload: record if payload["text"] == "본 글" else None
    assert send(Llm(), "본 글").json()["existing"] == record
    assert "existing" not in send(Llm(), "새 글").json()


def test_web_chat_counts_against_the_daily_limit(send, agent, session):
    class Charged(Llm):
        def extract(self, *args, **kwargs):
            quota.charge()  # 진짜 adapter가 부르기 직전에 하는 일
            return super().extract(*args, **kwargs)

    settings.change(session, settings.DAILY_LLM_LIMIT, 1, "admin")
    assert send(Charged()).json()["status"] == "accepted"
    response = send(Charged(), "한 번 더")
    assert (response.status_code, response.json()["code"]) == (422, "INVALID_INPUT")
    assert "횟수" in response.json()["message"] and len(agent.inbox) == 1
