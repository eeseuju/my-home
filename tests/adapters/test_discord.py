"""진짜 Discord 대신 가짜로 시험한다. 저장은 내 컴퓨터와 CI의 DB에 진짜로 한다."""

import json
import logging
import os
import socket
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

import pytest
from requests import ConnectTimeout, ReadTimeout, Response, Session
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from globee.adapters.discord import Discord, open_discord
from globee.core.db import migrate
from globee.core.errors import (
    LookupUnavailable,
    RejectedError,
    ResultUnknownError,
    RetryableError,
)
from globee.core.models import AgentInstallation, MessagePost, Run, Workspace

URL = "https://discord.com/api/webhooks/123/SECRET-TOKEN"
DATA = {"content": "오늘의 매물 알림"}


@pytest.fixture
def engine():
    """임시 공간에 진짜로 저장한다. 보내기 전에 저장됐는지 봐야 해서 취소 방식은 못 쓴다."""
    url = make_url(os.environ.get("DATABASE_URL") or "postgresql://")
    if url.host not in ("localhost", "127.0.0.1"):
        pytest.skip("진짜로 저장하는 시험은 내 컴퓨터의 DB와 CI에서만 한다")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"test_{uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f"create schema {schema}"))
    here = create_engine(
        url.update_query_dict({"options": f"-csearch_path={schema}"}),
        hide_parameters=True,
    )
    with here.begin() as conn:
        migrate(conn)
    yield here
    here.dispose()
    with admin.begin() as conn:
        conn.execute(text(f"drop schema {schema} cascade"))
    admin.dispose()


@pytest.fixture
def db(engine):
    return sessionmaker(engine, expire_on_commit=False).begin


@pytest.fixture
def marker(db):
    """실제 실행기처럼 실행 ID를 표식으로 쓴다."""
    with db() as session:
        globe = Workspace(owner_user_id="user-1", name="my-home")
        session.add(globe)
        session.flush()
        installation = AgentInstallation(workspace_id=globe.id, agent="fake")
        session.add(installation)
        session.flush()
        run = Run(installation_id=installation.id, business_key="k", status="EXECUTING")
        session.add(run)
        session.flush()
        return str(run.id)


def record(db, marker):
    with db() as session:
        post = session.get(MessagePost, marker)
        return post and (post.status, post.message_id)


def answer(status, body=None):
    response = Response()
    response.status_code = status
    response._content = json.dumps(body or {}).encode()
    return response


class FakeDiscord:
    def __init__(self):
        self.messages = {}
        self.webhook_gone = False
        self.sent = []  # 보낸 요청 종류
        self.bodies = []  # 올릴 때 받은 (params, json)
        self.faults = []  # 다음 요청부터 차례로 낼 문제. None이면 정상
        self.on_post = lambda: None

    def request(self, method, url, timeout, allow_redirects, params=None, json=None):
        self.sent.append(method)
        fault = self.faults.pop(0) if self.faults else None
        if isinstance(fault, int):
            return answer(fault)
        if isinstance(fault, Response):
            return fault
        if fault is ConnectTimeout:  # Discord에 닿지 못했다
            raise fault(url)
        response = self.handle(method, url.rsplit("/", 1)[-1], params, json)
        if fault:  # Discord는 처리했는데 응답이 끊겼다
            raise fault(url)
        return response

    def handle(self, method, last, params, body):
        if self.webhook_gone:
            return answer(404, {"code": 10015, "message": "Unknown Webhook"})
        if method == "POST":
            self.on_post()
            self.bodies.append((params, body))
            message_id = f"msg{len(self.bodies)}"
            self.messages[message_id] = {"id": message_id, **body}
            return answer(200, self.messages[message_id])
        if last not in self.messages:
            return answer(404, {"code": 10008, "message": "Unknown Message"})
        if method == "DELETE":
            del self.messages[last]
            return answer(204)
        return answer(200, self.messages[last])


@pytest.fixture
def server():
    return FakeDiscord()


@pytest.fixture
def discord(server, db):
    return Discord(server, URL, db=db)


def test_post_find_verify_and_undo(server, discord, db, marker):
    action = discord.post_message_action()
    assert action.name == "discord.post_message"
    assert action.find_existing(marker) is None

    message_id = action.do(DATA, marker)
    assert action.find_existing(marker) == message_id
    assert action.verify(message_id)
    assert record(db, marker) == ("sent", message_id)
    assert server.bodies == [
        ({"wait": "true"}, {**DATA, "allowed_mentions": {"parse": []}})
    ]

    action.undo(message_id)
    assert not action.verify(message_id)
    action.undo(message_id)  # 이미 지워졌어도 성공이다


def test_sending_is_committed_before_the_request(server, discord, db, engine, marker):
    seen = []
    server.on_post = lambda: seen.append(
        (engine.pool.checkedout(), record(db, marker))  # 다른 연결에서도 보인다
    )

    discord.post(DATA, marker)
    assert seen == [(0, ("sending", None))]  # 요청하는 동안 열린 트랜잭션이 없다


def test_same_marker_is_posted_once(server, discord, marker):
    assert discord.post(DATA, marker) == discord.post(DATA, marker)
    assert server.sent == ["POST"]


def test_two_at_once_post_once(server, discord, marker):
    posting, release = threading.Event(), threading.Event()

    def hold():
        posting.set()
        release.wait(10)

    server.on_post = hold
    first = threading.Thread(target=discord.post, args=(DATA, marker))
    first.start()
    try:
        assert posting.wait(10)
        server.on_post = lambda: None
        with pytest.raises(ResultUnknownError):
            discord.post(DATA, marker)
    finally:
        release.set()
        first.join(10)
    assert server.sent == ["POST"]


@pytest.mark.parametrize(
    "fault", [ReadTimeout, ConnectTimeout, 500, 503, answer(200), answer(204)]
)
def test_unknown_result_is_never_sent_again(server, discord, db, marker, fault):
    server.faults = [fault]

    with pytest.raises(ResultUnknownError):
        discord.post(DATA, marker)
    assert record(db, marker) == ("sending", None)
    with pytest.raises(LookupUnavailable):
        discord.find(marker)
    with pytest.raises(ResultUnknownError):
        discord.post(DATA, marker)
    assert server.sent == ["POST"]


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
def test_rejection_removes_the_record(server, discord, db, marker, status):
    server.faults = [status]

    with pytest.raises(RejectedError):
        discord.post(DATA, marker)
    assert record(db, marker) is None
    assert discord.find(marker) is None
    assert (
        discord.post(DATA, marker) == "wh123:msg1"
    )  # 올라간 적이 없으니 다시 보낼 수 있다


def test_save_failure_does_not_post_twice(server, db, marker):
    broken = []

    def flaky():
        if broken:
            raise OperationalError("update", {}, Exception())
        return db()

    server.on_post = lambda: broken.append(True)
    discord = Discord(server, URL, db=flaky)

    with pytest.raises(ResultUnknownError):
        discord.post(DATA, marker)
    broken.clear()
    server.on_post = lambda: None
    with pytest.raises(ResultUnknownError):
        discord.post(DATA, marker)
    assert server.sent == ["POST"]
    assert record(db, marker) == ("sending", None)


@pytest.mark.parametrize("content", [None, "", "  \n", 5, "가" * 2001])
def test_bad_content_is_not_sent_or_recorded(server, discord, db, marker, content):
    with pytest.raises(RejectedError):
        discord.post({"content": content}, marker)
    assert server.sent == []
    assert record(db, marker) is None


def test_longest_content_is_allowed(discord, marker):
    assert discord.post({"content": "가" * 2000}, marker)


def test_missing_webhook_is_not_missing_message(server, discord):
    server.webhook_gone = True

    with pytest.raises(LookupUnavailable):
        discord.exists("msg1")
    with pytest.raises(RejectedError):
        discord.delete("msg1")


@pytest.mark.parametrize("faults", [[ReadTimeout, 500, 429], [403]])
def test_failed_lookup_is_not_missing(server, discord, faults):
    server.faults = list(faults)

    with pytest.raises(LookupUnavailable):
        discord.exists("msg1")
    assert server.sent == ["GET"] * len(faults)


def test_rate_limited_lookup_is_retried(server, discord):
    server.messages["msg1"] = {"id": "msg1"}
    server.faults = [429]

    assert discord.exists("msg1")
    assert server.sent == ["GET", "GET"]


@pytest.mark.parametrize(
    ("fault", "error"), [(ReadTimeout, ResultUnknownError), (429, RejectedError)]
)
def test_failed_delete(server, discord, fault, error):
    server.faults = [fault]

    with pytest.raises(error):
        discord.delete("msg1")


class Webhook(BaseHTTPRequestHandler):
    """진짜 requests가 부를 내 컴퓨터의 가짜 웹훅. 늘 403이나 500을 답한다."""

    status = 403

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(self.status)
        self.send_header("Location", "/moved")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):  # 진짜 웹훅 주소도 GET에는 웹훅 정보를 준다
        body = b'{"id": "webhook-id"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("status", [403, 500, None])  # None: 연결할 수 없다
def test_address_and_content_do_not_leak(monkeypatch, caplog, db, marker, status):
    caplog.set_level(logging.DEBUG)
    webhook = ThreadingHTTPServer(("127.0.0.1", 0), Webhook)
    threading.Thread(target=webhook.serve_forever, daemon=True).start()
    monkeypatch.setattr(Webhook, "status", status)
    port = webhook.server_port if status else _closed_port()
    session = Session()
    session.trust_env = False  # 프록시를 거치지 않는다
    url = f"http://127.0.0.1:{port}/api/webhooks/123/SECRET-TOKEN"

    # 오류 기록에는 소스 줄도 찍혀서 글을 호출 줄에 직접 적지 않는다
    data = {"content": "비밀 글"}

    with pytest.raises((RejectedError, ResultUnknownError)) as caught:
        Discord(session, url, db=db).post(data, marker)
    webhook.shutdown()

    shown = "".join(traceback.format_exception(caught.value)) + caplog.text
    assert "SECRET-TOKEN" not in shown
    assert "비밀 글" not in shown
    if status:  # urllib3가 경로를 적는 로그가 실제로 있었고, 가려졌다
        assert "/webhooks/***" in caplog.text


def test_redirect_is_not_posted(monkeypatch, db, marker):
    webhook = ThreadingHTTPServer(("127.0.0.1", 0), Webhook)
    threading.Thread(target=webhook.serve_forever, daemon=True).start()
    monkeypatch.setattr(Webhook, "status", 301)
    session = Session()
    session.trust_env = False
    url = f"http://127.0.0.1:{webhook.server_port}/api/webhooks/123/SECRET-TOKEN"

    with pytest.raises(RejectedError):
        Discord(session, url, db=db).post(DATA, marker)
    webhook.shutdown()
    assert record(db, marker) is None


@pytest.mark.parametrize(
    "url",
    [
        None,
        "your-webhook-url",
        "discord.com/api/webhooks/123/SECRET-TOKEN",
        "http://discord.com/api/webhooks/123/SECRET-TOKEN",
        "https://discord..com/api/webhooks/123/SECRET-TOKEN",
        "https://discord.com.example.com/api/webhooks/123/SECRET-TOKEN",
        f'"{URL}"',
    ],
)
def test_wrong_webhook_is_rejected_before_sending(monkeypatch, url):
    monkeypatch.delenv("DISCORD_WEBHOOK_DOG", raising=False)
    if url:
        monkeypatch.setenv("DISCORD_WEBHOOK_DOG", url)

    with pytest.raises(RejectedError) as caught:
        open_discord("dog")
    assert "SECRET-TOKEN" not in str(caught.value)


def test_webhook_is_read_by_name(monkeypatch):
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    monkeypatch.setenv("DISCORD_WEBHOOK_DOG", URL)

    assert open_discord("dog").url == URL


@pytest.mark.parametrize(
    "result, error",
    [
        (200, None),
        (404, RejectedError),
        (429, RetryableError),
        (500, ResultUnknownError),
    ],
)
def test_notify_mutes_mentions_and_hides_url(monkeypatch, result, error):
    seen = {}

    def request(method, url, **kwargs):
        seen.update(kwargs["json"])
        return answer(result)

    session = Session()
    monkeypatch.setattr(session, "request", request)
    discord = Discord(session, URL)  # DB를 쓰지 않는다

    if error is None:
        discord.notify("@everyone 알림")
    else:
        with pytest.raises(error) as raised:
            discord.notify("@everyone 알림")
        assert "SECRET" not in str(raised.value)
    assert seen["allowed_mentions"] == {"parse": []}


@pytest.mark.parametrize("fault", [ConnectTimeout, ReadTimeout, 429, 500, 503])
def test_short_failure_is_read_again_after_a_wait(server, discord, waits, fault):
    server.messages["msg1"] = {"id": "msg1"}
    server.faults = [fault]

    assert discord.exists("msg1")
    assert server.sent == ["GET"] * 2 and waits == [1]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_clear_answer_is_not_read_again(server, discord, waits, status):
    server.faults = [status]

    with pytest.raises(LookupUnavailable):
        discord.exists("msg1")
    assert server.sent == ["GET"] and waits == []


CHANNEL = "https://discord.com/api/v10/channels/42"
OTHER = "https://discord.com/api/v10/channels/43"


def use_bot(monkeypatch, token="fake.bot-token", channel="42"):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", token)
    monkeypatch.setenv("DISCORD_CHANNEL_ID", channel)
    monkeypatch.delenv("DISCORD_WEBHOOK_FRIDGE", raising=False)


def test_bot_posts_finds_and_undoes(monkeypatch, server, db, marker):
    use_bot(monkeypatch)
    bot = open_discord("fridge")  # 웹훅 주소 없이 봇만으로 된다
    assert bot.session.headers["Authorization"] == "Bot fake.bot-token"
    assert bot.session.headers["User-Agent"].startswith("DiscordBot (")
    urls = []

    def request(method, url, **more):
        urls.append((method, url))
        return server.request(method, url, **more)

    bot.session, bot.db = SimpleNamespace(request=request), db
    message_id = bot.post(DATA, marker)
    assert bot.find(marker) == message_id and bot.exists(message_id)
    bot.delete(message_id)
    assert not bot.exists(message_id)
    assert message_id == "ch42:msg1"
    one = f"{CHANNEL}/messages/msg1"
    assert urls == [
        ("POST", f"{CHANNEL}/messages"),
        ("GET", one),
        ("DELETE", one),
        ("GET", one),
    ]
    params, body = server.bodies[0]
    assert params is None and body["allowed_mentions"] == {"parse": []}


@pytest.mark.parametrize(
    "setting",
    [
        {"token": ""},
        {"token": "your-bot-token"},
        {"token": "broken token\n"},
        {"channel": ""},
        {"channel": "000000000000000000"},
    ],
)
def test_without_bot_the_webhook_is_used(monkeypatch, setting):
    use_bot(monkeypatch, **setting)
    monkeypatch.setenv("DISCORD_WEBHOOK_FRIDGE", URL)
    found = open_discord("fridge")
    assert found.post_url == URL and "Authorization" not in found.session.headers


@pytest.fixture
def places(monkeypatch, db):
    """웹훅과 채널마다 따로 글을 가진 가짜. open_discord가 만드는 접속을 바꿔 낀다."""
    found = {URL: FakeDiscord(), CHANNEL: FakeDiscord(), OTHER: FakeDiscord()}

    def request(method, url, **more):
        base = next(b for b in found if url == b or url.startswith(f"{b}/"))
        return found[base].request(method, url, **more)

    monkeypatch.setattr(
        "globee.adapters.discord.Session",
        lambda: SimpleNamespace(headers={}, request=request),
    )

    def opened(bot_channel="", webhook=True):
        use_bot(monkeypatch, token="fake.bot-token" if bot_channel else "")
        monkeypatch.setenv("DISCORD_CHANNEL_ID", bot_channel)
        if webhook:
            monkeypatch.setenv("DISCORD_WEBHOOK_FRIDGE", URL)
        client = open_discord("fridge")
        client.db = db
        return client

    return SimpleNamespace(at=found, opened=opened)


def test_webhook_post_is_checked_and_deleted_after_bot_is_set(places, marker):
    posted = places.opened().post(DATA, marker)
    bot = places.opened("42")
    assert bot.find(marker) == posted and bot.exists(posted)
    bot.delete(posted)
    assert places.at[URL].messages == {} and places.at[CHANNEL].sent == []


def test_bot_post_is_found_after_the_channel_changes(places, marker):
    posted = places.opened("42").post(DATA, marker)
    for later in (places.opened("43"), places.opened("43", webhook=False)):
        assert later.exists(posted)
    later.delete(posted)
    assert places.at[CHANNEL].messages == {}


@pytest.mark.parametrize(
    ("first", "then"),
    [
        ({}, {"bot_channel": "42", "webhook": False}),  # 웹훅 주소를 뺐다
        ({"bot_channel": "42"}, {}),  # 봇을 뺐다
    ],
)
def test_unreachable_post_is_not_called_missing(places, marker, first, then):
    posted = places.opened(**first).post(DATA, marker)
    later = places.opened(**then)
    with pytest.raises(LookupUnavailable):
        later.exists(posted)
    with pytest.raises(RejectedError):
        later.delete(posted)
    assert sum(len(one.messages) for one in places.at.values()) == 1


def test_old_record_without_place_goes_to_the_webhook(places, marker):
    places.opened().post(DATA, marker)  # 가짜 웹훅에 msg1이 생긴다
    assert places.opened("42").exists("msg1")
    with pytest.raises(LookupUnavailable):
        places.opened("42", webhook=False).exists("msg1")


def test_each_agent_can_have_its_own_channel(monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "abc.def")
    monkeypatch.setenv("DISCORD_CHANNEL_ID", "11")
    monkeypatch.setenv("DISCORD_CHANNEL_ID_FRIDGE", "22")
    monkeypatch.setenv("DISCORD_CHANNEL_ID_DOG", "틀린 값")
    monkeypatch.setenv("DISCORD_CHANNEL_ID_CALENDAR", "33")
    monkeypatch.setenv("DISCORD_CHANNEL_ID_FORGE", "44")  # 보지 않는다
    names = ("fridge", "dog", "forge", "calendar", "organizer")
    places = [open_discord(n).place for n in names]
    assert places == ["ch22", "ch11", "ch11", "ch33", "ch33"]
