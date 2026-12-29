"""LLM 호출 기록과 승인·거절 표시를 Phoenix로 보낸다. 글, 사진, 답은 보내지 않는다."""

import logging
import os
import threading
from collections.abc import Callable
from functools import partial
from typing import Any

import requests
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

log = logging.getLogger(__name__)


def start_tracing(endpoint: str) -> None:
    """서버가 켜질 때 한 번만 부른다. 부르지 않으면 아무것도 보내지 않는다."""
    provider = TracerProvider(
        resource=Resource({"openinference.project.name": "globee"})
    )
    # 뒤에서 모아 보낸다. Phoenix가 꺼져 있어도 에이전트는 기다리지 않는다
    exporter = OTLPSpanExporter(f"{endpoint.rstrip('/')}/v1/traces", timeout=5)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)


def decision_feedback() -> Callable[[str, bool], object] | None:
    """Runner에 넘길 함수. Phoenix를 켜지 않았으면 None."""
    endpoint = os.environ.get("PHOENIX_COLLECTOR_ENDPOINT")
    return partial(send_decision, endpoint) if endpoint else None


def send_decision(endpoint: str, session_id: str, approved: bool) -> threading.Thread:
    """승인·거절을 그 실행의 LLM 기록(세션)에 붙인다. 승인한 사람을 기다리게 하지 않는다.

    실행 번호와 승인 여부만 보낸다. LLM을 부르지 않은 실행은 세션이 없어 버려진다.
    """
    body: dict[str, Any] = {
        "data": [
            {
                "name": "approval",
                "annotator_kind": "HUMAN",
                "session_id": session_id,
                "result": {
                    "label": "approved" if approved else "rejected",
                    "score": int(approved),
                },
            }
        ]
    }
    url = f"{endpoint.rstrip('/')}/v1/session_annotations"

    def post() -> None:
        try:
            requests.post(url, json=body, timeout=5).raise_for_status()
        except Exception as error:  # 표시는 없어도 된다
            log.info("Phoenix 표시 실패 (%s)", type(error).__name__)

    thread = threading.Thread(target=post, daemon=True)
    thread.start()
    return thread
