"""Open-Meteo 시간별 예보를 읽는다. https://open-meteo.com/en/docs"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

from requests import RequestException, Response, Session

from globee.core.errors import LookupUnavailable, RetryableError
from globee.core.retry import retry_read
from globee.core.toolcalls import tracked

URL = "https://api.open-meteo.com/v1/forecast"
SEOUL = ZoneInfo("Asia/Seoul")
HOUR = timedelta(hours=1)
FIELDS = ("temperature_2m", "precipitation", "snowfall")


@dataclass(frozen=True)
class SlotForecast:
    """운동 시간에 걸치는 예보의 최저 기온과 시간당 최대 강수·강설량."""

    celsius: float
    precipitation_mm: float
    snowfall_cm: float


class OpenMeteo:
    def __init__(self, session: Session) -> None:
        self.session = session

    @tracked("open_meteo.forecast")
    def forecast(
        self, lat: float, lon: float, start: datetime, end: datetime
    ) -> SlotForecast:
        start, end = start.astimezone(SEOUL), end.astimezone(SEOUL)
        # 강수·강설은 표기된 시각까지 직전 한 시간의 합계다.
        hour = start.replace(minute=0, second=0, microsecond=0)
        through = end.replace(minute=0, second=0, microsecond=0)
        if through < end:
            through += HOUR
        stamps = [
            (hour + HOUR * offset).strftime("%Y-%m-%dT%H:%M")
            for offset in range((through - hour) // HOUR + 1)
        ]
        # 기온은 순간값이므로 운동이 끝난 다음 정각의 값은 제외한다.
        temperature_stamps = stamps if through == end else stamps[:-1]
        params = {
            "latitude": lat,
            "longitude": lon,
            "timezone": SEOUL.key,
            "hourly": ",".join(FIELDS),
            "start_date": hour.date().isoformat(),
            "end_date": through.date().isoformat(),
        }

        try:
            response = retry_read(lambda: self._read(params))
            hourly = response.json()["hourly"]
            indexes = {stamp: i for i, stamp in enumerate(hourly["time"])}
            temperatures, precipitation, snowfall = (
                [_number(hourly[field][indexes[stamp]]) for stamp in times]
                for field, times in zip(
                    FIELDS, (temperature_stamps, stamps[1:], stamps[1:]), strict=True
                )
            )
            return SlotForecast(min(temperatures), max(precipitation), max(snowfall))
        except (RetryableError, KeyError, IndexError, TypeError, ValueError):
            raise LookupUnavailable("운동 시간의 예보를 확인하지 못했어요") from None

    def _read(self, params: dict) -> Response:
        try:
            response = self.session.get(
                URL, params=params, timeout=5, allow_redirects=False
            )
        except RequestException:
            raise RetryableError("날씨 조회가 지연됐어요") from None
        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableError("날씨 조회를 잠시 사용할 수 없어요")
        if response.status_code != 200:
            raise LookupUnavailable("날씨 조회 요청이 거절됐어요")
        return response


def _number(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(value)
    ):
        raise ValueError("시간별 예보 값이 비어 있거나 숫자가 아닙니다")
    return float(value)


def open_meteo() -> OpenMeteo:
    return OpenMeteo(Session())
