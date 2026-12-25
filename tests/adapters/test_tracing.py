"""Phoenix로 보내는 기록에 글과 답이 섞이지 않는지 가짜 수신 서버로 시험한다."""

import base64
import json
import socket
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from pydantic import BaseModel
from requests import ReadTimeout, Response

from globee.adapters.llm import ImageInput, OpenAILLM
from globee.adapters.tracing import start_tracing
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.errors import RejectedError, RetryableError
from globee.core.log import current_run
from globee.core.runner import Runner


class Note(BaseModel):
    text: str


class FakeOpenAI:
    def __init__(self, result):
        self.result = result

    def post(self, url, **kwargs):
        if isinstance(self.result, Exception):
            raise self.result
        response = Response()
        response.status_code, response._content = 200, json.dumps(self.result).encode()
        return response


def answer(text):
    message = {"type": "message", "content": [{"type": "output_text", "text": text}]}
    usage = {"input_tokens": 120, "output_tokens": 40}
    return {"status": "completed", "output": [message], "usage": usage}


@pytest.fixture
def phoenix(monkeypatch):
    """받은 요청 본문을 모으는 가짜 Phoenix."""
    bodies = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            bodies.append(
                (self.path, self.rfile.read(int(self.headers["Content-Length"])))
            )
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    made = []
    monkeypatch.setattr(trace, "set_tracer_provider", made.append)
    start_tracing(f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setattr(trace, "get_tracer", made[0].get_tracer)
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: made[0])

    def _received():
        made[0].force_flush()
        return bodies

    yield _received
    made[0].shutdown()
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(
    ("result", "error", "outcomes"),
    [
        (answer('{"text": "비밀 답"}'), None, ["ok"]),
        (answer("비밀 답"), RejectedError, ["validation_failed"] * 3),
        (ReadTimeout("비밀 오류"), RetryableError, ["network_error"] * 3),
    ],
)
def test_only_numbers_are_sent(phoenix, result, error, outcomes):
    llm = OpenAILLM(FakeOpenAI(result), api_key="비밀 키", model="gpt-6-luna")
    token = current_run.set("dog:run-1")
    try:
        if error:
            with pytest.raises(error):
                llm.extract("비밀 지시", "비밀 글", Note)
        else:
            llm.extract("비밀 지시", "비밀 글", Note)
    finally:
        current_run.reset(token)

    spans = []
    for path, body in phoenix():
        assert path == "/v1/traces"
        assert "비밀".encode() not in body
        for group in ExportTraceServiceRequest.FromString(body).resource_spans:
            spans += [span for scope in group.scope_spans for span in scope.spans]
    found = [{a.key: a.value for a in span.attributes} for span in spans]
    assert [a["globee.outcome"].string_value for a in found] == outcomes
    assert found[0]["session.id"].string_value == "dog:run-1"
    expected = 0 if outcomes[0] == "network_error" else 160
    assert found[0]["llm.token_count.total"].int_value == expected
    assert not any(span.events for span in spans)  # 오류 문구도 남기지 않는다


def test_photo_address_and_feedback_are_not_sent(phoenix):
    photo = b"\x89PNG\r\n\x1a\nsecret-photo"
    llm = OpenAILLM(FakeOpenAI(answer('{"text": "OO동 123-4"}')), "secret-key", "m")

    with pytest.raises(RejectedError):
        llm.extract(
            "지시",
            "OO동 123-4",
            Note,
            images=[ImageInput(photo, "image/png")],
            check=lambda note: f"주소가 틀렸어요: {note.text}",
        )

    bodies = [body for _, body in phoenix()]
    assert bodies
    for body in bodies:
        for secret in (
            b"secret-photo",
            base64.b64encode(photo),
            b"123-4",
            b"secret-key",
        ):
            assert secret not in body


def test_api_requests_are_not_sent(phoenix):
    """FastAPI는 추적이 켜져 있으면 요청 주소를 스스로 보낸다."""
    client = TestClient(create_app(Runner([]), fixed_token("t" * 32, "user-1")))
    client.get("/workspaces?secret=1")
    client.get("/secret-path")
    assert phoenix() == []


@pytest.mark.parametrize("listening", [False, True])  # 꺼짐, 켜졌지만 답이 없음
def test_dead_phoenix_does_not_delay_or_fail(monkeypatch, listening):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    if listening:
        server.listen()
    made = []
    monkeypatch.setattr(trace, "set_tracer_provider", made.append)
    start_tracing(f"http://127.0.0.1:{server.getsockname()[1]}")
    monkeypatch.setattr(trace, "get_tracer", made[0].get_tracer)
    llm = OpenAILLM(FakeOpenAI(answer('{"text": "답"}')), "k", "m")

    try:
        started = time.monotonic()
        assert llm.extract("지시", "글", Note).text == "답"
        assert time.monotonic() - started < 1  # 보내기를 기다리면 몇 초가 걸린다
    finally:
        server.close()
        made[0].shutdown()
