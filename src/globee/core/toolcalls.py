"""판단할 때 하는 조회를 실행별로 센다.

어댑터의 조회 함수에 @tracked를 붙이면 메모리에 숫자만 더한다. 저장은 runner가 한다.
인자와 돌려받은 값, 오류 문구는 읽지 않는다.
"""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

# 지금 실행의 통. 실행 밖에서는 None이라 세지 않는다
_box: ContextVar[dict[str, dict] | None] = ContextVar("tool_calls", default=None)
# 그래프가 노드를 나란히 돌리면 같은 통에 동시에 더한다
_lock = threading.Lock()


@contextmanager
def collect_calls() -> Iterator[dict[str, dict]]:
    """이 안에서 부른 조회를 도구별로 모은다."""
    box: dict[str, dict] = {}
    token = _box.set(box)
    try:
        yield box
    finally:
        _box.reset(token)


def tracked[**P, R](tool: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    def wrap(call: Callable[P, R]) -> Callable[P, R]:
        @wraps(call)
        def run(*args: P.args, **kwargs: P.kwargs) -> R:
            box = _box.get()
            if box is None:
                return call(*args, **kwargs)
            started = time.monotonic()
            error = None
            try:
                return call(*args, **kwargs)
            except Exception as failed:
                error = type(failed).__name__
                raise
            finally:
                _add(box, tool, time.monotonic() - started, error)

        return run

    return wrap


def _add(box: dict[str, dict], tool: str, seconds: float, error: str | None) -> None:
    with _lock:
        total = box.setdefault(
            tool, {"calls": 0, "failed": 0, "seconds": 0.0, "errors": {}}
        )
        total["calls"] += 1
        total["seconds"] += seconds
        if error:
            total["failed"] += 1
            total["errors"][error] = total["errors"].get(error, 0) + 1


def summaries(box: dict[str, dict]) -> list[dict]:
    """audit에 남길 모양. 도구마다 한 줄이다."""
    return [
        {
            "tool": tool,
            "result": "error" if total["failed"] else "ok",
            "calls": total["calls"],
            "failed": total["failed"],
            "ms": round(total["seconds"] * 1000),
            "errors": total["errors"],
        }
        for tool, total in box.items()
    ]
