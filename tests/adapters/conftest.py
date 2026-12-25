import pytest

from globee.core import retry


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """조회를 다시 할 때 실제로 쉬지 않고, 쉬려던 시간만 모은다."""
    slept: list[float] = []
    monkeypatch.setattr(retry.time, "sleep", slept.append)
    return slept
