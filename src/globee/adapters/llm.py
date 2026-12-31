"""OpenAI Responses API로 글(과 사진)을 정해진 Pydantic 형식으로 받는다."""

import base64
import logging
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from opentelemetry import trace
from opentelemetry.trace import StatusCode
from pydantic import BaseModel, ValidationError
from requests import RequestException, Response, Session

from globee.core import connections, quota, settings
from globee.core.errors import InvalidInput, RejectedError, RetryableError
from globee.core.log import current_run
from globee.core.toolcalls import note_retry, tracked

API_URL = "https://api.openai.com/v1/responses"
MAX_ATTEMPTS = 3
WEB_SEARCH_ATTEMPTS = 2  # 웹 검색은 느리고 호출마다 돈이 더 든다
DEFAULT_TIMEOUT = 30.0
WEB_SEARCH_TIMEOUT = 90.0  # 웹 검색은 여러 페이지를 읽어서 오래 걸린다
# OpenAI 공식 문서(File inputs / Images and vision): 파일당 50MB 미만, PNG/JPEG/WEBP/GIF
MAX_IMAGE_BYTES = 50 * 1024 * 1024
ALLOWED_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
_NON_RETRYABLE_429_CODES = frozenset(
    {
        "insufficient_quota",
        "credit_balance_exhausted",
        "billing_hard_limit_reached",
    }
)

T = TypeVar("T", bound=BaseModel)
logger = logging.getLogger("globee.adapters.llm")


class LLMRefusedError(RejectedError):
    """모델이 안전 정책 등으로 답을 거절했다. 다시 시도하지 않는다."""


class LLMBadAnswerError(RejectedError):
    """답이 끝내 정해진 형식이나 검사에 맞지 않았다."""


@dataclass(frozen=True)
class ImageInput:
    """모델에 함께 보낼 사진. bytes와 MIME 종류를 받는다."""

    data: bytes
    media_type: str


def _matches_signature(data: bytes, media_type: str) -> bool:
    if media_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if media_type == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if media_type == "image/gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    return False


def _validate_images(images: Sequence[ImageInput]) -> None:
    for image in images:
        if image.media_type not in ALLOWED_IMAGE_TYPES:
            raise InvalidInput("지원하지 않는 사진 형식입니다")
        if not image.data:
            raise InvalidInput("빈 사진은 보낼 수 없습니다")
        if len(image.data) >= MAX_IMAGE_BYTES:
            raise InvalidInput("사진이 너무 큽니다 (50MB 이상)")
        if not _matches_signature(image.data, image.media_type):
            raise InvalidInput("사진 내용과 형식이 일치하지 않습니다")


def _make_strict_schema(node: Any) -> Any:
    """OpenAI strict JSON Schema 규칙에 맞게 additionalProperties/required/$ref를 정리한다."""
    if isinstance(node, list):
        return [_make_strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node and "$defs" in node:  # 맨 위가 참조뿐이면 그 정의를 펼친다
        name = node["$ref"].removeprefix("#/$defs/")
        node = {**node["$defs"][name], "$defs": node["$defs"]}
    if "$ref" in node:
        return {"$ref": node["$ref"]}
    # OpenAI SDK처럼 기본값 null은 뺀다. 값이 없으면 어차피 모델이 null을 보낸다
    out = {
        key: _make_strict_schema(value)
        for key, value in node.items()
        if not (key == "default" and value is None)
    }
    if out.get("type") == "object" and isinstance(out.get("properties"), dict):
        out["additionalProperties"] = False
        out["required"] = list(out["properties"].keys())
    return out


def _build_user_content(
    user_text: str, images: Sequence[ImageInput], feedback: str | None
) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = [{"type": "input_text", "text": user_text}]
    for image in images:
        encoded = base64.b64encode(image.data).decode("ascii")
        content.append(
            {
                "type": "input_image",
                "image_url": f"data:{image.media_type};base64,{encoded}",
            }
        )
    if feedback:
        content.append(
            {
                "type": "input_text",
                "text": f"이전 응답이 검사에 실패했습니다. 수정해 주세요: {feedback}",
            }
        )
    return content


def _extract_usage(body: dict[str, Any]) -> tuple[int | None, int | None]:
    usage = body.get("usage")
    if not isinstance(usage, dict):
        return None, None
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    return (
        input_tokens
        if isinstance(input_tokens, int) and not isinstance(input_tokens, bool)
        else None,
        output_tokens
        if isinstance(output_tokens, int) and not isinstance(output_tokens, bool)
        else None,
    )


def _error_code(response: Response) -> str | None:
    try:
        data = response.json()
    except ValueError:
        return None
    err = data.get("error") if isinstance(data, dict) else None
    if not isinstance(err, dict):
        return None
    code = err.get("code") or err.get("type")
    return code if isinstance(code, str) else None


def _parse_output_items(body: dict[str, Any]) -> tuple[bool, str | None]:
    """(거절 여부, 모델 출력 텍스트)를 돌려준다. message 항목만 읽는다."""
    output = body.get("output")
    if not isinstance(output, list):
        return False, None
    texts: list[str] = []
    for item in output:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        content = item.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = part.get("type")
            if part_type == "refusal":
                return True, None
            if part_type == "output_text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
    if not texts:
        return False, None
    return False, texts[-1]


class OpenAILLM:
    def __init__(
        self,
        session: Session,
        api_key: str,
        model: str,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.session = session
        self._api_key = api_key
        self.model = model
        self.timeout = timeout

    def _log_usage(
        self,
        attempt: int,
        elapsed_ms: int,
        input_tokens: int | None,
        output_tokens: int | None,
        outcome: str,
    ) -> None:
        logger.info(
            "llm_call model=%s attempt=%d input_tokens=%s output_tokens=%s "
            "elapsed_ms=%d outcome=%s",
            self.model,
            attempt,
            "-" if input_tokens is None else input_tokens,
            "-" if output_tokens is None else output_tokens,
            elapsed_ms,
            outcome,
        )
        # Phoenix에도 같은 숫자만 남긴다. 켜지 않았으면 아무 일도 하지 않는다
        now = time.time_ns()
        span = trace.get_tracer("globee").start_span(
            "llm.extract",
            start_time=now - elapsed_ms * 1_000_000,
            attributes={
                "openinference.span.kind": "LLM",
                "llm.model_name": self.model,
                "llm.token_count.prompt": input_tokens or 0,
                "llm.token_count.completion": output_tokens or 0,
                "llm.token_count.total": (input_tokens or 0) + (output_tokens or 0),
                "session.id": current_run.get(),  # 예: "dog:1a2b"
                "globee.attempt": attempt,
                "globee.outcome": outcome,
            },
        )
        span.set_status(StatusCode.OK if outcome == "ok" else StatusCode.ERROR)
        span.end(now)

    @tracked("llm.extract")
    def extract(
        self,
        instructions: str,
        user_text: str,
        schema: type[T],
        *,
        images: Sequence[ImageInput] = (),
        check: Callable[[T], str | None] | None = None,
        web_search: bool = False,
    ) -> T:
        """글(과 사진)을 지시문에 따라 schema 형식으로 돌려준다.

        - user_text는 instructions와 섞지 않고 따로 보낸다.
        - tool은 web_search=True일 때 웹 검색 하나만 켠다. store=False로 저장 옵션을 끈다.
        - 호출은 처음을 포함해 최대 3번이다. 웹 검색은 2번이다.
        """
        _validate_images(images)
        strict_schema = _make_strict_schema(schema.model_json_schema())
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        feedback: str | None = None
        attempts = WEB_SEARCH_ATTEMPTS if web_search else MAX_ATTEMPTS
        model = _chosen_model() or self.model

        for attempt in range(1, attempts + 1):
            if attempt > 1:
                note_retry(read=True)  # LLM 호출은 밖을 바꾸지 않는다
            quota.charge()  # 다시 부르는 것도 비용이라 한 번씩 센다
            payload: dict[str, Any] = {
                "model": model,
                "instructions": instructions,
                "input": [
                    {
                        "role": "user",
                        "content": _build_user_content(user_text, images, feedback),
                    }
                ],
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": schema.__name__,
                        "schema": strict_schema,
                        "strict": True,
                    }
                },
                "store": False,
            }
            if web_search:
                payload["tools"] = [{"type": "web_search"}]
            timeout = (
                max(self.timeout, WEB_SEARCH_TIMEOUT) if web_search else self.timeout
            )

            started = time.monotonic()
            try:
                response = self.session.post(
                    API_URL, headers=headers, json=payload, timeout=timeout
                )
            except RequestException:
                elapsed_ms = int((time.monotonic() - started) * 1000)
                self._log_usage(attempt, elapsed_ms, None, None, "network_error")
                if attempt == attempts:
                    raise RetryableError(
                        "LLM 호출에 실패했습니다 (네트워크·시간 초과)"
                    ) from None
                continue

            elapsed_ms = int((time.monotonic() - started) * 1000)
            status = response.status_code

            if status == 429:
                code = _error_code(response)
                if code in _NON_RETRYABLE_429_CODES:
                    self._log_usage(attempt, elapsed_ms, None, None, "http_429_quota")
                    raise RejectedError("LLM 한도가 소진되었습니다") from None
                self._log_usage(attempt, elapsed_ms, None, None, "http_429")
                if attempt == attempts:
                    raise RetryableError("LLM 요청이 너무 많습니다 (429)") from None
                continue

            if status >= 500:
                self._log_usage(attempt, elapsed_ms, None, None, f"http_{status}")
                if attempt == attempts:
                    raise RetryableError(f"LLM 서버 오류입니다 ({status})") from None
                continue

            if status >= 400:
                self._log_usage(attempt, elapsed_ms, None, None, f"http_{status}")
                raise RejectedError(f"LLM 요청이 거절되었습니다 ({status})") from None

            try:
                body = response.json()
            except ValueError:
                self._log_usage(attempt, elapsed_ms, None, None, "invalid_body")
                if attempt == attempts:
                    raise RejectedError("LLM 응답 형식이 깨졌습니다") from None
                continue

            if not isinstance(body, dict):
                self._log_usage(attempt, elapsed_ms, None, None, "invalid_body")
                if attempt == attempts:
                    raise RejectedError("LLM 응답 형식이 깨졌습니다") from None
                continue

            input_tokens, output_tokens = _extract_usage(body)
            refused, text = _parse_output_items(body)

            if refused:
                self._log_usage(
                    attempt, elapsed_ms, input_tokens, output_tokens, "refused"
                )
                raise LLMRefusedError("LLM이 답을 거절했습니다") from None

            if body.get("status") == "incomplete":
                self._log_usage(
                    attempt, elapsed_ms, input_tokens, output_tokens, "incomplete"
                )
                raise LLMBadAnswerError(
                    "LLM 응답이 길이 제한 등으로 잘렸습니다"
                ) from None

            if body.get("status") == "failed":
                self._log_usage(
                    attempt, elapsed_ms, input_tokens, output_tokens, "failed"
                )
                raise RejectedError("LLM 응답 생성에 실패했습니다") from None

            if text is None:
                self._log_usage(
                    attempt, elapsed_ms, input_tokens, output_tokens, "missing_output"
                )
                feedback = "정해진 JSON 형식으로 답해 주세요."
                if attempt == attempts:
                    raise LLMBadAnswerError("LLM 응답에 결과가 없습니다") from None
                continue

            try:
                parsed = schema.model_validate_json(text)
            except ValidationError:
                self._log_usage(
                    attempt,
                    elapsed_ms,
                    input_tokens,
                    output_tokens,
                    "validation_failed",
                )
                feedback = "요구한 스키마와 타입에 맞게 다시 답해 주세요."
                if attempt == attempts:
                    raise LLMBadAnswerError(
                        "LLM 응답이 스키마 검사를 통과하지 못했습니다"
                    ) from None
                continue

            if check is not None:
                reason = check(parsed)
                if reason is not None:
                    self._log_usage(
                        attempt, elapsed_ms, input_tokens, output_tokens, "check_failed"
                    )
                    feedback = reason.strip() or "조건에 맞게 다시 답해 주세요."
                    if attempt == attempts:
                        raise LLMBadAnswerError(
                            "LLM 응답이 추가 검사를 통과하지 못했습니다"
                        ) from None
                    continue

            self._log_usage(attempt, elapsed_ms, input_tokens, output_tokens, "ok")
            return parsed

        raise RejectedError("LLM 호출 재시도를 모두 소진했습니다")  # pragma: no cover


# 글로브 밖(봇의 말 알아듣기)에서 쓸 관리자 선택. 봇이 주기적으로 적는다
_outside_model = ""


def use_model(name: str) -> None:
    global _outside_model
    _outside_model = name


def _chosen_model() -> str:
    """관리자가 고른 모델. 없으면 빈 글."""
    current = connections.current()
    if current is None:
        return _outside_model
    with current[0]() as session:
        return settings.value(session, settings.LLM_MODEL, "")


def open_llm() -> OpenAILLM:
    """환경변수(LLM_API_KEY, LLM_MODEL)로 OpenAILLM을 만든다. import 시점에는 읽지 않는다."""
    return OpenAILLM(
        session=Session(),
        api_key=os.environ["LLM_API_KEY"],
        model=os.environ["LLM_MODEL"],
    )
