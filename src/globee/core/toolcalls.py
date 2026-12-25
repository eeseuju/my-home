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

from langgraph.config import get_config

# 지금 실행의 통. 실행 밖에서는 None이라 세지 않는다
_box: ContextVar[dict[tuple[str | None, str], dict] | None] = ContextVar(
    "tool_calls", default=None
)
# 지금 부르는 도구의 [외부에 쓰기를 다시 보낸 횟수, 읽기를 다시 한 횟수]
_retries: ContextVar[list[int] | None] = ContextVar("tool_retries", default=None)
# 그래프가 노드를 나란히 돌리면 같은 통에 동시에 더한다
_lock = threading.Lock()


@contextmanager
def collect_calls() -> Iterator[dict[tuple[str | None, str], dict]]:
    """이 안에서 부른 조회를 도구별로 모은다."""
    box: dict[tuple[str | None, str], dict] = {}
    token = _box.set(box)
    try:
        yield box
    finally:
        _box.reset(token)


def current_node() -> str | None:
    """지금 돌고 있는 그래프 노드의 이름. 노드 밖이면 None."""
    try:
        return get_config().get("metadata", {}).get("langgraph_node")
    except RuntimeError:
        return None


@contextmanager
def without_lookups() -> Iterator[None]:
    """Action 안의 읽기는 그 도구 기록에 들어가니 조회로 또 세지 않는다."""
    token = _box.set(None)
    try:
        yield
    finally:
        _box.reset(token)


@contextmanager
def count_retries() -> Iterator[list[int]]:
    """이 안에서 다시 시도한 횟수를 센다. 겹쳐 쓰면 바깥에도 더한다."""
    outer = _retries.get()
    mine = [0, 0]
    token = _retries.set(mine)
    try:
        yield mine
    finally:
        _retries.reset(token)
        if outer is not None:
            outer[0] += mine[0]
            outer[1] += mine[1]


def note_retry(*, read: bool = False) -> None:
    """같은 외부 호출을 다시 보내기 직전에 부른다. 바꾸는 것이 없는 호출은 read."""
    if (count := _retries.get()) is not None:
        count[read] += 1


def tracked[**P, R](tool: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    def wrap(call: Callable[P, R]) -> Callable[P, R]:
        @wraps(call)
        def run(*args: P.args, **kwargs: P.kwargs) -> R:
            box = _box.get()
            if box is None:
                return call(*args, **kwargs)
            started = time.monotonic()
            error = None
            with count_retries() as retries:
                try:
                    return call(*args, **kwargs)
                except Exception as failed:
                    error = type(failed).__name__
                    raise
                finally:
                    seconds = time.monotonic() - started
                    _add(box, (current_node(), tool), seconds, retries, error)

        return run

    return wrap


def _add(
    box: dict[tuple[str | None, str], dict],
    key: tuple[str | None, str],
    seconds: float,
    retries: list[int],
    error: str | None,
) -> None:
    with _lock:
        total = box.setdefault(
            key,
            {
                "calls": 0,
                "failed": 0,
                "retries": 0,
                "read_retries": 0,
                "seconds": 0.0,
                "errors": {},
            },
        )
        total["calls"] += 1
        total["retries"] += retries[0]
        total["read_retries"] += retries[1]
        total["seconds"] += seconds
        if error:
            total["failed"] += 1
            total["errors"][error] = total["errors"].get(error, 0) + 1


def summaries(box: dict[tuple[str | None, str], dict]) -> list[dict]:
    """audit에 남길 모양. 노드와 도구마다 한 줄이다."""
    return [
        {
            "node": node,
            "tool": tool,
            "result": "error" if total["failed"] else "ok",
            "calls": total["calls"],
            "failed": total["failed"],
            "retries": total["retries"],
            "read_retries": total["read_retries"],
            "ms": round(total["seconds"] * 1000),
            "errors": total["errors"],
        }
        for (node, tool), total in box.items()
    ]
