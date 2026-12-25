import pytest

from globee.core import retry
from globee.core.errors import RejectedError, RetryableError


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    slept = []
    monkeypatch.setattr(retry.time, "sleep", slept.append)
    return slept


def failing(times, error):
    calls = []

    def read():
        calls.append(1)
        if len(calls) <= times:
            raise error("잠깐 안 됨")
        return "ok"

    return read, calls


def test_reads_again_after_a_short_failure(waits):
    read, calls = failing(2, RetryableError)
    assert retry.retry_read(read) == "ok"
    assert len(calls) == 3 and waits == [1, 3]


def test_stops_after_three_tries():
    read, calls = failing(9, RetryableError)
    with pytest.raises(RetryableError):
        retry.retry_read(read)
    assert len(calls) == 3


def test_clear_refusal_is_not_tried_again():
    read, calls = failing(9, RejectedError)
    with pytest.raises(RejectedError):
        retry.retry_read(read)
    assert len(calls) == 1
