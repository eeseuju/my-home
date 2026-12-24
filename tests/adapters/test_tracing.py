"""Phoenix로 보내는 기록에 글과 답이 섞이지 않는지 가짜 수신 서버로 시험한다."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from opentelemetry import trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from pydantic import BaseModel
from requests import ReadTimeout, Response

from globee.adapters.llm import OpenAILLM
from globee.adapters.tracing import start_tracing
from globee.core.errors import RejectedError, RetryableError
from globee.core.log import current_run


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
