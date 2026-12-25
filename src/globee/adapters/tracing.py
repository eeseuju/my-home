"""LLM 호출 기록을 Phoenix로 보낸다. 글, 사진, 답은 보내지 않는다."""

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def start_tracing(endpoint: str) -> None:
    """서버가 켜질 때 한 번만 부른다. 부르지 않으면 아무것도 보내지 않는다."""
    provider = TracerProvider(
        resource=Resource({"openinference.project.name": "globee"})
    )
    # 뒤에서 모아 보낸다. Phoenix가 꺼져 있어도 에이전트는 기다리지 않는다
    exporter = OTLPSpanExporter(f"{endpoint.rstrip('/')}/v1/traces", timeout=5)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
