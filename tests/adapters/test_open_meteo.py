from datetime import datetime
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from requests import Timeout

from globee.adapters.open_meteo import OpenMeteo, SlotForecast
from globee.core.errors import LookupUnavailable

SEOUL = ZoneInfo("Asia/Seoul")
START = datetime(2026, 12, 24, 18, 30, tzinfo=SEOUL)
END = datetime(2026, 12, 24, 19, 30, tzinfo=SEOUL)


def test_uses_hourly_totals_covering_the_slot():
    session = Mock()
    response = session.get.return_value
    response.status_code = 200
    response.json.return_value = {
        "hourly": {
            "time": ["2026-12-24T18:00", "2026-12-24T19:00", "2026-12-24T20:00"],
            "temperature_2m": [-20, 3, -4],
            "precipitation": [20, 0, 0.8],
            "snowfall": [20, 0.5, 0],
        }
    }

    assert OpenMeteo(session).forecast(37.5, 127.0, START, END) == SlotForecast(
        -20, 0.8, 0.5
    )
    params = session.get.call_args.kwargs["params"]
    assert params["timezone"] == "Asia/Seoul"
    assert params["start_date"] == params["end_date"] == "2026-12-24"


@pytest.mark.parametrize("status", [400, 200])
def test_rejected_or_incomplete_forecast_is_unavailable(status):
    session = Mock()
    session.get.return_value.status_code = status
    session.get.return_value.json.return_value = {"hourly": {"time": []}}

    with pytest.raises(LookupUnavailable):
        OpenMeteo(session).forecast(37.5, 127.0, START, END)

    assert session.get.call_count == 1


def test_timeout_retries_then_reports_unavailable(monkeypatch):
    monkeypatch.setattr("globee.core.retry.WAITS", (0, 0))
    session = Mock()
    session.get.side_effect = Timeout("좌표가 들어간 요청 URL")

    with pytest.raises(LookupUnavailable) as caught:
        OpenMeteo(session).forecast(37.5, 127.0, START, END)

    assert session.get.call_count == 3
    assert "좌표" not in str(caught.value)
