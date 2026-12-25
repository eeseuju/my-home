"""조회만 다시 시도한다. 쓰기는 두 번 만들어질 수 있어 여기에 넣지 않는다."""

import time
from collections.abc import Callable

from globee.core.errors import RetryableError
from globee.core.toolcalls import note_retry

WAITS = (1, 3)  # 초. 처음 한 번에 더해 두 번까지 다시 한다


def retry_read[T](read: Callable[[], T]) -> T:
    """RetryableError일 때만 잠시 쉬고 다시 부른다. 끝까지 안 되면 그 오류를 그대로 낸다."""
    for wait in WAITS:
        try:
            return read()
        except RetryableError:
            time.sleep(wait)
            note_retry(read=True)
    return read()
