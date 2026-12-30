"""탐지견 T1~T8 시나리오 자동 시험.

외부 서비스는 가짜다. 실제 서비스로 하는 T1~T8 증빙을 대신하지 않는다.
기준: drafts/scenario-plan.md (2026-12-25 확정). 예상 결과를 시험에 맞춰 바꾸지 않는다.
결정 26번으로 Todoist 할 일 대신 Discord 집보기 확인 카드를 올린다. 할 일로 시험하던\nT6.3, T7, T8은 Discord로 바꿨다. 확정 표(plan.md)의 글은 그대로다.\n"""

import json
from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient
from requests import ReadTimeout, Response

from globee.adapters.discord import Discord
from globee.adapters.google_calendar import GoogleCalendar
from globee.adapters.llm import OpenAILLM
from globee.agents.dog import DogAgent
from globee.core import retry
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.runner import Runner
from tests.agents.dog.conftest import FakePublicHTTP

TOKEN = "t" * 32
GOOD_TEXT = "OO동 123-4 OO빌라 3층 투룸, 전용 49㎡, 전세 2억 9천"
OTHER_TEXT = "OO동 123-4 OO빌라 4층 투룸, 전용 49㎡, 전세 2억 9천"
NO_ADDR_TEXT = "OO빌라 3층 투룸, 전용 49㎡, 전세 2억 9천"

GOOD_INFO = {
    "address": "OO동 123-4",
    "deposit_manwon": 29000,
    "monthly_rent_manwon": None,
    "area_m2": 49,
    "floor": 3,
    "house_type": "연립다세대",
    "building_name": "OO빌라",
}
NO_ADDR_INFO = GOOD_INFO | {"address": None}


def _json_response(body, status=200):
    made = Response()
    made.status_code = status
    made._content = json.dumps(body).encode()
    return made


class FakeCalendarHTTP:
    """Google Calendar API를 흉내 내며 만든 일정을 기억한다."""

    def __init__(self):
        self.events: dict[str, dict] = {}
        self.lose_first_post = False
        self.reject_create = False
        self._lost_once = False

    def request(self, method, url, timeout=None, params=None, json=None, **kwargs):
        if method == "POST" and url.endswith("/freeBusy"):
            return _json_response({"calendars": {"primary": {"busy": []}}}, 200)
        if method == "POST":
            if self.reject_create:
                return _json_response({"error": {"message": "refused"}}, 403)
            eid = json["id"]
            if eid in self.events:
                return _json_response({"error": {"message": "duplicate"}}, 409)
            self.events[eid] = dict(json, status="confirmed")
            if self.lose_first_post and not self._lost_once:
                self._lost_once = True
                raise ReadTimeout("simulated response loss")
            return _json_response(self.events[eid], 200)
        if method == "GET":
            if url.endswith("/events"):
                items = list(self.events.values())
                prop = (params or {}).get("privateExtendedProperty")
                if prop:
                    props = [prop] if isinstance(prop, str) else list(prop)
                    for item in props:
                        key, _, val = item.partition("=")
                        items = [
                            ev
                            for ev in items
                            if ev.get("extendedProperties", {})
                            .get("private", {})
                            .get(key)
                            == val
                        ]
                return _json_response({"items": items}, 200)
            eid = url.rsplit("/", 1)[-1]
            if eid in self.events:
                return _json_response(self.events[eid], 200)
            return _json_response({}, 404)
        if method == "DELETE":
            eid = url.rsplit("/", 1)[-1]
            if eid in self.events:
                del self.events[eid]
                return _json_response({}, 204)
            return _json_response({}, 404)
        return _json_response({}, 405)

    def remaining(self) -> list[str]:
        return sorted(self.events)


class FakeDiscordHTTP:
    """Discord 웹훅을 흉내 낸다. 올리기, 조회, 지우기."""

    def __init__(self):
        self.messages: dict[str, str] = {}
        self.posts = 0
        self.timeout = False
        self.refuse = False

    def request(self, method, url, timeout=None, json=None, **kwargs):
        last = url.rsplit("/", 1)[-1]
        if method == "POST":
            self.posts += 1
            if self.timeout:
                raise ReadTimeout("simulated discord timeout")
            if self.refuse:
                return _json_response({"message": "refused"}, 400)
            self.messages[f"m{self.posts}"] = json["content"]
            return _json_response({"id": f"m{self.posts}"})
        if method == "DELETE":
            self.messages.pop(last, None)
            return _json_response({}, 204)
        if last in self.messages:
            return _json_response({"id": last})
        return _json_response({"code": 10008}, 404)


class FakeOpenAIHTTP:
    def __init__(self):
        self.answer = GOOD_INFO
        self.raw_content = None
        self.calls = 0

    def post(self, url, headers, json=None, timeout=None):
        self.calls += 1
        text = self.raw_content
        if text is None:
            import json as _json

            text = _json.dumps(self.answer)
        part = {"type": "output_text", "text": text}
        return _json_response({"output": [{"type": "message", "content": [part]}]}, 200)


class Env:
    """실제 API + 스케줄 함수 + 실행기 + 가짜 외부 저장소 묶음."""

    def __init__(self, session, monkeypatch):
        monkeypatch.setattr(retry.time, "sleep", lambda seconds: None)
        self.session = session
        self.cal_http = FakeCalendarHTTP()
        self.llm_http = FakeOpenAIHTTP()
        self.public = FakePublicHTTP()
        self.discord_http = FakeDiscordHTTP()

        def db():
            return nullcontext(session)

        cal = GoogleCalendar(self.cal_http, "primary")
        llm = OpenAILLM(self.llm_http, "test-key", "test-model")
        hook = "https://discord.com/api/webhooks/1/fake"
        discord = Discord(self.discord_http, hook, db)
        agent = DogAgent(
            calendar=lambda: cal,
            db=db,
            llm=lambda: llm,
            public=self.public.data,
            discord=lambda: discord,
        )
        self.runner = Runner([agent], db=db)

        def make_client(user="user-1", token: str | None = TOKEN):
            app = create_app(self.runner, fixed_token(TOKEN, user))
            headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
            return TestClient(
                app,
                headers=headers,
                raise_server_exceptions=False,
            )

        self.make_client = make_client
        self.client = make_client()
        self.ws = self.client.post("/workspaces", json={"name": "시험"}).json()["id"]
        installed = self.client.put(f"/workspaces/{self.ws}/agents/dog")
        assert installed.status_code == 200

    def trigger(self, text: str):
        resp = self.client.post(
            f"/workspaces/{self.ws}/agents/dog/trigger", json={"text": text}
        )
        assert resp.status_code == 202
        return resp

    def runs(self) -> list[dict]:
        return self.client.get(
            f"/workspaces/{self.ws}/runs", params={"agent": "dog"}
        ).json()

    def run_detail(self, run_id: str) -> dict:
        return self.client.get(f"/runs/{run_id}").json()

    def approve(self, run_id: str, approved: bool = True, client=None):
        who = client or self.client
        return who.post(f"/approvals/{run_id}/decision", json={"approved": approved})

    def questions(self) -> list[dict]:
        return self.client.get(f"/workspaces/{self.ws}/agents/dog/questions").json()

    def schedule_once(self):
        self.runner.run_scheduled("dog")


@pytest.fixture
def env(session, monkeypatch):
    return Env(session, monkeypatch)


def _start_waiting(env: Env, text: str = GOOD_TEXT) -> str:
    env.trigger(text)
    env.schedule_once()
    [run] = env.runs()
    assert run["status"] == "WAITING_APPROVAL"
    return run["run_id"]


def test_t1_approve_creates_event_and_card(env):
    run_id = _start_waiting(env)
    assert env.cal_http.remaining() == []

    resp = env.approve(run_id, approved=True)
    assert resp.status_code == 200 and resp.json()["status"] == "SUCCEEDED"
    assert env.run_detail(run_id)["status"] == "SUCCEEDED"
    [event] = env.cal_http.events.values()
    assert "- [ ] " in event["description"] and "123-4" not in event["description"]
    [card] = env.discord_http.messages.values()
    assert card.startswith("🏠 집보기 확인 카드 · OO동\n방문: ")
    assert "판정: " in card and "- [ ] " in card and "123-4" not in card


def test_t2_reject_changes_nothing(env):
    run_id = _start_waiting(env, OTHER_TEXT)
    assert env.cal_http.remaining() == []

    resp = env.approve(run_id, approved=False)
    assert resp.status_code == 200 and resp.json()["status"] == "REJECTED"
    assert env.run_detail(run_id)["status"] == "REJECTED"
    assert env.cal_http.remaining() == [] and env.discord_http.posts == 0


def test_t3_1_missing_address_skips_and_asks_question(env):
    env.llm_http.answer = NO_ADDR_INFO
    env.trigger(NO_ADDR_TEXT)
    env.schedule_once()

    [run] = env.runs()
    assert run["status"] == "SKIPPED"
    assert env.questions()
    assert env.client.get(f"/approvals/{run['run_id']}").status_code == 409
    assert env.approve(run["run_id"]).status_code == 409
    assert env.cal_http.remaining() == []


def test_t3_2_broken_llm_output_fails_within_three_calls(env):
    env.llm_http.raw_content = "not valid json {{"
    env.trigger(GOOD_TEXT)
    env.schedule_once()

    [run] = env.runs()
    assert run["status"] == "FAILED"
    assert 1 <= env.llm_http.calls <= 3
    assert env.cal_http.remaining() == []


def test_t4_resubmitting_t1_listing_creates_no_new_run(env):
    run_id = _start_waiting(env)
    assert env.approve(run_id).json()["status"] == "SUCCEEDED"

    env.trigger(GOOD_TEXT)
    env.schedule_once()
    runs = env.runs()
    assert len(runs) == 1 and runs[0]["run_id"] == run_id
    assert len(env.cal_http.remaining()) == 1


def test_t5_1_duplicate_approve_returns_409(env):
    run_id = _start_waiting(env)
    assert env.approve(run_id).json()["status"] == "SUCCEEDED"

    again = env.approve(run_id)
    assert again.status_code == 409
    assert env.run_detail(run_id)["status"] == "SUCCEEDED"
    assert len(env.cal_http.remaining()) == 1


def test_t5_2_unauthorized_and_forbidden_approve_keep_waiting(env):
    run_id = _start_waiting(env)

    no_header = env.approve(run_id, client=env.make_client(token=None))
    other_user = env.approve(run_id, client=env.make_client(user="user-2"))
    assert no_header.status_code == 401
    assert other_user.status_code == 403
    assert env.run_detail(run_id)["status"] == "WAITING_APPROVAL"
    assert env.cal_http.remaining() == []


def test_t6_1_trade_lookup_timeout_retries_twice_then_fails(env):
    def timeout_trade(url, params, timeout):
        if "Trade" in url:
            env.public.calls.append(("trade", params.get("DEAL_YMD")))
            raise ReadTimeout("simulated trade timeout")
        return FakePublicHTTP.get(env.public, url, params, timeout)

    orig = env.public.get
    env.public.get = timeout_trade
    try:
        env.trigger(GOOD_TEXT)
        env.schedule_once()
    finally:
        env.public.get = orig

    [run] = env.runs()
    assert run["status"] == "FAILED"
    trade_calls = [c for c in env.public.calls if c[0] == "trade"]
    assert len(trade_calls) == 3  # 첫 시도 + 다시 2번
    assert env.cal_http.remaining() == []


def test_t6_2_calendar_response_lost_finds_existing_and_succeeds(env):
    env.cal_http.lose_first_post = True
    run_id = _start_waiting(env)

    resp = env.approve(run_id)
    assert resp.status_code == 200 and resp.json()["status"] == "SUCCEEDED"
    assert len(env.cal_http.remaining()) == 1


def test_t6_3_card_unknown_result_is_not_resent(env):
    env.discord_http.timeout = True
    run_id = _start_waiting(env)

    resp = env.approve(run_id)
    assert resp.status_code == 200 and resp.json()["status"] == "MANUAL_REQUIRED"
    assert env.discord_http.posts == 1
    assert len(env.cal_http.remaining()) == 1


def test_t7_refused_card_removes_the_event(env):
    env.discord_http.refuse = True
    run_id = _start_waiting(env)

    resp = env.approve(run_id)
    assert resp.status_code == 200 and resp.json()["status"] == "COMPENSATED"
    assert env.cal_http.remaining() == [] and env.discord_http.messages == {}


def test_t8_event_left_behind_requires_manual_check(env, monkeypatch):
    env.discord_http.refuse = True
    request = env.cal_http.request

    def keep(method, url, **kwargs):
        if method == "DELETE":
            return _json_response({"error": {"message": "refused"}}, 403)
        return request(method, url, **kwargs)

    monkeypatch.setattr(env.cal_http, "request", keep)
    run_id = _start_waiting(env)

    resp = env.approve(run_id)
    assert resp.status_code == 200 and resp.json()["status"] == "MANUAL_REQUIRED"
    assert len(env.cal_http.remaining()) == 1


def test_calendar_refusal_posts_no_card(env):
    env.cal_http.reject_create = True
    run_id = _start_waiting(env)

    resp = env.approve(run_id)
    assert resp.status_code == 200 and resp.json()["status"] == "FAILED"
    assert env.cal_http.remaining() == [] and env.discord_http.posts == 0
