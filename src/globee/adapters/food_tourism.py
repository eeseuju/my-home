"""서울관광재단 음식관광 DB 읽기. 서울 식당의 주소, 좌표, 메뉴, 가격, 영업시간.

지역이나 식당으로 좁히는 기능이 없고 늘 전체를 1,000개씩 준다. 그래서 물을 때마다
부르지 않고, 한 번에 모두 받아 정리 요정의 테이블에 옮겨 둔다.
정의서: https://seoul.openapi.redtable.global
"""

import logging
import os
import time

from requests import RequestException, Session

from globee.adapters.public_data import _hide_query
from globee.core.errors import LookupUnavailable, RetryableError
from globee.core.retry import retry_read

API = "https://seoul.openapi.redtable.global/api"
RESTAURANTS, HOURS, MENUS = "/rstr", "/rstr/oprt", "/menu/korean"
PAGE_SIZE = 1000  # 서버가 정한 값. 바꿔 달라고 해도 그대로 준다
MAX_PAGES = 2000
TIMEOUT = 20
GAP = 0.3  # 초. 한꺼번에 많이 부르면 429로 막힌다
BLOCKED_WAITS = (15, 30, 60)  # 429를 받으면 쉬는 시간. 끝까지 막히면 그만둔다

# 키가 요청 주소에 들어가서 urllib3 로그에서 가린다
for _name in ("urllib3.connectionpool", "urllib3.connection"):
    logging.getLogger(_name).addFilter(_hide_query)


class FoodTourism:
    def __init__(self, session: Session, token: str) -> None:
        self.session, self._token = session, token

    def rows(self, path: str) -> list[dict]:
        """한 종류를 끝까지 읽는다. 한 쪽이라도 못 받으면 일부만 주지 않고 오류를 낸다."""
        first, total = self._page(path, 1)
        last = -(-total // PAGE_SIZE)
        if last > MAX_PAGES:
            raise LookupUnavailable("음식관광 DB가 예상보다 큽니다")
        found = list(first)
        for number in range(2, last + 1):
            time.sleep(GAP)
            found += self._page(path, number)[0]
        return found

    def _page(self, path: str, number: int) -> tuple[list[dict], int]:
        def once() -> tuple[list[dict], int]:
            for wait in (*BLOCKED_WAITS, 0):
                try:
                    response = self.session.get(
                        API + path,
                        params={"serviceKey": self._token, "pageNo": str(number)},
                        timeout=TIMEOUT,
                    )
                except RequestException:  # 오류 글에 키가 든 주소가 있어 버린다
                    raise RetryableError("음식관광 DB를 읽을 수 없습니다") from None
                if response.status_code != 429 or not wait:
                    break
                time.sleep(wait)
            if response.status_code == 429:
                raise LookupUnavailable("음식관광 DB가 요청이 많다고 막았습니다")
            if response.status_code >= 500:
                raise RetryableError("음식관광 DB를 읽을 수 없습니다")
            try:
                data = response.json()
                code = str(data["header"]["resultCode"])
                if code != "00":  # 30: 등록되지 않은 토큰
                    raise LookupUnavailable(f"음식관광 DB 조회 거절: {code[:10]}")
                rows, total = data["body"], int(data["header"]["totalCount"])
            except (ValueError, KeyError, TypeError):
                raise LookupUnavailable("음식관광 DB의 답을 읽을 수 없습니다") from None
            if not isinstance(rows, list) or not rows:
                raise LookupUnavailable("음식관광 DB의 답이 비어 있습니다")
            return rows, total

        try:
            return retry_read(once)
        except RetryableError:
            raise LookupUnavailable("음식관광 DB를 읽을 수 없습니다") from None


def open_food_tourism() -> FoodTourism:
    token = os.environ.get("SEOUL_FOOD_API_TOKEN")
    if not token:
        raise LookupUnavailable("SEOUL_FOOD_API_TOKEN이 없습니다")
    return FoodTourism(Session(), token)
