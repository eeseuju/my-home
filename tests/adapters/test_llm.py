"""진짜 OpenAI 대신 가짜 응답으로 LLM 어댑터를 시험한다."""

import base64
import importlib
import json
import logging

import pytest
from pydantic import BaseModel
from requests import ReadTimeout, Response

import globee.adapters.llm as llm_module
from globee.adapters.llm import (
    MAX_IMAGE_BYTES,
    ImageInput,
    LLMRefusedError,
    OpenAILLM,
    _extract_usage,
    _make_strict_schema,
)
from globee.core.errors import InvalidInput, RejectedError, RetryableError
from globee.core.toolcalls import collect_calls, summaries

SECRET_KEY = "sk-test-super-secret-key-987654"
INSTRUCTIONS = "매물 글에서 정보만 추출하세요. SECRET_INSTR_TOKEN"
USER_TEXT = "OO동 123-4 빌라 전세 2억 9천 SECRET_USER_TOKEN"
MODEL = "gpt-6-luna"
PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-png-body"
JPEG_BYTES = b"\xff\xd8\xfffake-jpeg-body"
WEBP_BYTES = b"RIFF\x12\x00\x00\x00WEBPVP8 "
GIF_BYTES = b"GIF89afake-gif-body"


class Listing(BaseModel):
    address: str
    deposit_manwon: int
    area_m2: float | None = None


def make_response(status: int, body: dict | str | None = None) -> Response:
    response = Response()
    response.status_code = status
    if isinstance(body, str):
        response._content = body.encode("utf-8")
    else:
        response._content = json.dumps(body or {}).encode("utf-8")
    return response


def ok_body(
    text: str | dict,
    *,
    status: str = "completed",
    input_tokens: int = 120,
    output_tokens: int = 40,
) -> dict:
    output_text = (
        text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    )
    return {
        "status": status,
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": output_text}],
            }
        ],
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


def refusal_body(
    reason: str = "SECRET_REFUSAL_TEXT",
    *,
    input_tokens: int = 90,
    output_tokens: int = 15,
) -> dict:
    return {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "content": [{"type": "refusal", "refusal": reason}],
            }
        ],
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


class FakeSession:
    def __init__(self, plan: list):
        self.plan = list(plan)
        self.calls: list[dict] = []

    def post(self, url: str, headers: dict, json: dict, timeout: float) -> Response:
        self.calls.append(
            {"url": url, "headers": headers, "json": json, "timeout": timeout}
        )
        step = self.plan.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def _assert_no_secrets(text: str, extra: tuple[str, ...] = ()) -> None:
    forbidden = (
        SECRET_KEY,
        "SECRET_INSTR_TOKEN",
        "SECRET_USER_TOKEN",
        "SECRET_REFUSAL_TEXT",
        "SECRET_ERROR_BODY",
        *extra,
    )
    for token in forbidden:
        assert token not in text


def test_extract_success_and_request_isolation(caplog):
    session = FakeSession(
        [
            make_response(
                200, ok_body({"address": "OO동 123-4", "deposit_manwon": 29000})
            )
        ]
    )
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        result = llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert result == Listing(address="OO동 123-4", deposit_manwon=29000, area_m2=None)
    assert len(session.calls) == 1

    call = session.calls[0]
    assert call["timeout"] > 0
    payload = call["json"]
    assert payload["model"] == MODEL
    assert payload["store"] is False
    assert "tools" not in payload
    assert payload["instructions"] == INSTRUCTIONS
    assert "SECRET_INSTR_TOKEN" not in json.dumps(payload["input"])
    assert payload["input"][0]["role"] == "user"
    assert payload["input"][0]["content"][0] == {
        "type": "input_text",
        "text": USER_TEXT,
    }

    fmt = payload["text"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["strict"] is True
    assert fmt["schema"]["additionalProperties"] is False
    assert set(fmt["schema"]["required"]) == {"address", "deposit_manwon", "area_m2"}

    assert f"model={MODEL}" in caplog.text
    assert "attempt=1" in caplog.text
    assert "input_tokens=120" in caplog.text
    assert "output_tokens=40" in caplog.text
    assert "elapsed_ms=" in caplog.text
    assert "outcome=ok" in caplog.text
    _assert_no_secrets(caplog.text, ("OO동 123-4", "29000"))


def test_retry_after_broken_json_then_success(caplog):
    session = FakeSession(
        [
            make_response(
                200, ok_body("{not-json", input_tokens=100, output_tokens=10)
            ),
            make_response(
                200,
                ok_body(
                    {"address": "OO동 123-4", "deposit_manwon": 29000},
                    input_tokens=110,
                    output_tokens=20,
                ),
            ),
        ]
    )
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        result = llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert result.deposit_manwon == 29000
    assert len(session.calls) == 2
    assert "input_tokens=100" in caplog.text
    assert "output_tokens=10" in caplog.text
    assert "outcome=validation_failed" in caplog.text
    assert "attempt=2" in caplog.text
    _assert_no_secrets(caplog.text, ("{not-json",))


def test_all_three_validation_failures_raise_without_cause(caplog):
    bad = make_response(200, ok_body({"address": "OO동"}))  # deposit_manwon 누락
    session = FakeSession([bad, bad, bad])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        with pytest.raises(RejectedError) as exc_info:
            llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert len(session.calls) == 3
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__ is True
    _assert_no_secrets(str(exc_info.value))
    _assert_no_secrets(caplog.text)


def test_custom_check_retry_and_failure(caplog):
    wrong = make_response(
        200, ok_body({"address": "OO동 123-4", "deposit_manwon": 99999})
    )
    right = make_response(
        200, ok_body({"address": "OO동 123-4", "deposit_manwon": 29000})
    )
    session = FakeSession([wrong, right])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    def check_deposit(item: Listing) -> str | None:
        if item.deposit_manwon != 29000:
            return "SECRET_CHECK_VALUE 보증금이 원문과 다릅니다"
        return None

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        result = llm.extract(INSTRUCTIONS, USER_TEXT, Listing, check=check_deposit)

    assert result.deposit_manwon == 29000
    assert len(session.calls) == 2
    assert "outcome=check_failed" in caplog.text
    assert "SECRET_CHECK_VALUE" not in caplog.text
    # 재시도 요청에는 수정 안내가 함께 간다
    second_content = session.calls[1]["json"]["input"][0]["content"]
    assert any(
        "보증금이 원문과 다릅니다" in part.get("text", "") for part in second_content
    )

    fail_session = FakeSession([wrong, wrong, wrong])
    fail_llm = OpenAILLM(fail_session, SECRET_KEY, MODEL)
    with pytest.raises(RejectedError) as exc_info:
        fail_llm.extract(INSTRUCTIONS, USER_TEXT, Listing, check=check_deposit)
    assert len(fail_session.calls) == 3
    assert "SECRET_CHECK_VALUE" not in str(exc_info.value)


def test_refusal_is_distinct_and_not_retried(caplog):
    session = FakeSession([make_response(200, refusal_body())])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        with pytest.raises(LLMRefusedError) as exc_info:
            llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert isinstance(exc_info.value, RejectedError)
    assert len(session.calls) == 1
    assert exc_info.value.__cause__ is None
    assert "input_tokens=90" in caplog.text
    assert "output_tokens=15" in caplog.text
    assert "outcome=refused" in caplog.text
    _assert_no_secrets(str(exc_info.value))
    _assert_no_secrets(caplog.text)


def test_truncated_response_is_not_success(caplog):
    session = FakeSession(
        [
            make_response(
                200,
                ok_body(
                    {"address": "OO동 123-4", "deposit_manwon": 29000},
                    status="incomplete",
                    input_tokens=100,
                    output_tokens=500,
                ),
            )
        ]
    )
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        with pytest.raises(RejectedError) as exc_info:
            llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert not isinstance(exc_info.value, LLMRefusedError)
    assert len(session.calls) == 1
    assert "input_tokens=100" in caplog.text
    assert "output_tokens=500" in caplog.text
    assert "outcome=incomplete" in caplog.text


def test_timeout_retries_three_times_and_hides_cause(caplog):
    timeout_exc = ReadTimeout(f"timeout with {SECRET_KEY} {USER_TEXT}")
    session = FakeSession([timeout_exc, timeout_exc, timeout_exc])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        with pytest.raises(RetryableError) as exc_info:
            llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert len(session.calls) == 3
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__ is True
    _assert_no_secrets(str(exc_info.value))
    _assert_no_secrets(caplog.text)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_transient_http_errors_retry_three_times(status, caplog):
    err = make_response(
        status,
        {"error": {"code": "rate_limit_exceeded", "message": "SECRET_ERROR_BODY"}},
    )
    session = FakeSession([err, err, err])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        with pytest.raises(RetryableError) as exc_info:
            llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert len(session.calls) == 3
    _assert_no_secrets(str(exc_info.value))
    _assert_no_secrets(caplog.text)


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "invalid_api_key"),
        (400, "invalid_request_error"),
        (429, "insufficient_quota"),
        (429, "credit_balance_exhausted"),
    ],
)
def test_non_retryable_http_errors_fail_immediately(status, code, caplog):
    err = make_response(
        status, {"error": {"code": code, "message": f"SECRET_ERROR_BODY {SECRET_KEY}"}}
    )
    session = FakeSession([err])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        with pytest.raises(RejectedError) as exc_info:
            llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert len(session.calls) == 1
    assert exc_info.value.__cause__ is None
    _assert_no_secrets(str(exc_info.value))
    _assert_no_secrets(caplog.text)


@pytest.mark.parametrize(
    ("data", "media_type"),
    [
        (PNG_BYTES, "image/png"),
        (JPEG_BYTES, "image/jpeg"),
        (WEBP_BYTES, "image/webp"),
        (GIF_BYTES, "image/gif"),
    ],
)
def test_valid_images_are_sent_as_data_url(data, media_type):
    session = FakeSession(
        [
            make_response(
                200, ok_body({"address": "OO동 123-4", "deposit_manwon": 29000})
            )
        ]
    )
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    llm.extract(
        INSTRUCTIONS,
        USER_TEXT,
        Listing,
        images=[ImageInput(data=data, media_type=media_type)],
    )

    content = session.calls[0]["json"]["input"][0]["content"]
    encoded = base64.b64encode(data).decode("ascii")
    assert content[1] == {
        "type": "input_image",
        "image_url": f"data:{media_type};base64,{encoded}",
    }


@pytest.mark.parametrize(
    "image",
    [
        ImageInput(data=b"svg", media_type="image/svg+xml"),
        ImageInput(data=b"", media_type="image/png"),
        ImageInput(data=PNG_BYTES + b"0" * MAX_IMAGE_BYTES, media_type="image/png"),
        ImageInput(
            data=PNG_BYTES + b"0" * (MAX_IMAGE_BYTES - len(PNG_BYTES)),
            media_type="image/png",
        ),
        ImageInput(data=JPEG_BYTES, media_type="image/png"),
    ],
)
def test_invalid_images_rejected_before_calling_api(image):
    session = FakeSession([])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with pytest.raises(InvalidInput):
        llm.extract(INSTRUCTIONS, USER_TEXT, Listing, images=[image])

    assert session.calls == []


def test_import_does_not_require_env_and_open_llm_reads_env(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    importlib.reload(llm_module)

    monkeypatch.setenv("LLM_API_KEY", SECRET_KEY)
    monkeypatch.setenv("LLM_MODEL", MODEL)
    client = llm_module.open_llm()
    assert client.model == MODEL
    assert isinstance(client, llm_module.OpenAILLM)


def test_make_strict_schema_handles_list_and_ref_siblings():
    raw = {
        "type": "object",
        "properties": {
            "choice": {
                "anyOf": [
                    {
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                    },
                    {"type": "null"},
                ]
            },
            "nested": {
                "$ref": "#/$defs/Sub",
                "default": None,
                "description": "should be stripped",
            },
        },
        "$defs": {
            "Sub": {
                "type": "object",
                "properties": {"value": {"type": "integer"}},
            }
        },
    }
    strict = _make_strict_schema(raw)

    assert strict["additionalProperties"] is False
    assert set(strict["required"]) == {"choice", "nested"}
    inline_obj = strict["properties"]["choice"]["anyOf"][0]
    assert inline_obj["additionalProperties"] is False
    assert inline_obj["required"] == ["name"]
    assert strict["properties"]["nested"] == {"$ref": "#/$defs/Sub"}
    assert strict["$defs"]["Sub"]["additionalProperties"] is False
    assert strict["$defs"]["Sub"]["required"] == ["value"]


def test_make_strict_schema_removes_null_default():
    class Item(BaseModel):
        area: float | None = None
        default: str  # 이름이 default인 칸은 남아야 한다

    strict = _make_strict_schema(Item.model_json_schema())

    assert "default" not in strict["properties"]["area"]
    assert set(strict["required"]) == {"area", "default"}


class Comment(BaseModel):
    text: str
    replies: list["Comment"]


def test_make_strict_schema_expands_top_level_ref():
    raw = Comment.model_json_schema()
    assert "$ref" in raw  # 자기를 품는 모델은 맨 위가 참조다

    strict = _make_strict_schema(raw)

    assert strict["type"] == "object"
    assert strict["required"] == ["text", "replies"]
    assert strict["additionalProperties"] is False
    assert strict["properties"]["replies"]["items"] == {"$ref": "#/$defs/Comment"}
    assert strict["$defs"]["Comment"]["additionalProperties"] is False


def test_status_failed_fails_immediately_without_retry(caplog):
    session = FakeSession(
        [
            make_response(
                200,
                {
                    "status": "failed",
                    "output": [],
                    "error": {"message": "SECRET_ERROR_BODY"},
                    "usage": {"input_tokens": 55, "output_tokens": 0},
                },
            )
        ]
    )
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        with pytest.raises(RejectedError) as exc_info:
            llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert len(session.calls) == 1
    assert exc_info.value.__cause__ is None
    assert "input_tokens=55" in caplog.text
    assert "output_tokens=0" in caplog.text
    assert "outcome=failed" in caplog.text
    _assert_no_secrets(str(exc_info.value))
    _assert_no_secrets(caplog.text)


def test_invalid_body_retries_without_adding_model_feedback(caplog):
    session = FakeSession(
        [
            make_response(200, "not-json-body"),
            make_response(
                200, ok_body({"address": "OO동 123-4", "deposit_manwon": 29000})
            ),
        ]
    )
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with caplog.at_level(logging.INFO, logger="globee.adapters.llm"):
        result = llm.extract(INSTRUCTIONS, USER_TEXT, Listing)

    assert result.deposit_manwon == 29000
    assert len(session.calls) == 2
    assert "outcome=invalid_body" in caplog.text
    # 응답 본문 자체가 깨진 것이므로 다음 요청에 모델 피드백을 덧붙이지 않는다
    second_content = session.calls[1]["json"]["input"][0]["content"]
    assert len(second_content) == 1


def test_extract_usage_ignores_bool_values():
    assert _extract_usage(
        {"usage": {"input_tokens": True, "output_tokens": False}}
    ) == (
        None,
        None,
    )
    assert _extract_usage({"usage": {"input_tokens": 12, "output_tokens": 3}}) == (
        12,
        3,
    )


def test_empty_check_reason_uses_default_feedback():
    wrong = make_response(
        200, ok_body({"address": "OO동 123-4", "deposit_manwon": 99999})
    )
    right = make_response(
        200, ok_body({"address": "OO동 123-4", "deposit_manwon": 29000})
    )
    session = FakeSession([wrong, right])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)
    calls = 0

    def check_empty(_: Listing) -> str | None:
        nonlocal calls
        calls += 1
        return "" if calls == 1 else None

    result = llm.extract(INSTRUCTIONS, USER_TEXT, Listing, check=check_empty)

    assert result.deposit_manwon == 29000
    assert len(session.calls) == 2
    second_content = session.calls[1]["json"]["input"][0]["content"]
    assert any(
        "조건에 맞게 다시 답해 주세요." in part.get("text", "")
        for part in second_content
    )


def test_extract_is_counted_once_even_when_asked_again():
    good = ok_body({"address": "OO동", "deposit_manwon": 29000})
    session = FakeSession([make_response(503), make_response(200, good)])

    with collect_calls() as box:
        OpenAILLM(session, SECRET_KEY, MODEL).extract(INSTRUCTIONS, USER_TEXT, Listing)

    [row] = summaries(box)
    assert (row["tool"], row["calls"], row["failed"]) == ("llm.extract", 1, 0)


def test_web_search_turns_on_only_the_search_tool():
    answer = {"address": "OO동 123-4", "deposit_manwon": 29000}
    body = ok_body(answer)
    body["output"].insert(0, {"type": "web_search_call", "status": "completed"})
    session = FakeSession([make_response(200, body)])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    result = llm.extract(INSTRUCTIONS, USER_TEXT, Listing, web_search=True)

    assert result.address == "OO동 123-4"
    payload = session.calls[0]["json"]
    assert payload["tools"] == [{"type": "web_search"}]
    assert payload["store"] is False
    assert session.calls[0]["timeout"] >= 90


def test_web_search_is_tried_only_twice():
    session = FakeSession([make_response(500, {}), make_response(500, {})])
    llm = OpenAILLM(session, SECRET_KEY, MODEL)

    with pytest.raises(RetryableError):
        llm.extract(INSTRUCTIONS, USER_TEXT, Listing, web_search=True)

    assert len(session.calls) == 2
