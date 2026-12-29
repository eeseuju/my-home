"""식품안전나라 조리식품 레시피 DB(COOKRCP01). 재료 이름으로 레시피를 찾는다. 읽기만 한다.

인증키는 요청 주소(path)에 들어간다. 그래서 오류 문구와 로그에 요청 주소를 남기지 않는다.
"""

import logging
import os
import re
from urllib.parse import quote

from requests import RequestException, Session

from globee.core.errors import LookupUnavailable, RejectedError, RetryableError
from globee.core.retry import retry_read
from globee.core.toolcalls import tracked

API = "https://openapi.foodsafetykorea.go.kr/api"
SERVICE = "COOKRCP01"
TIMEOUT = 10
MAX_RESULTS = 40  # 재료 하나로 가져올 레시피 수. 이 중 만들기 쉬운 것만 고른다
STEPS = 20  # MANUAL01 ~ MANUAL20
OK, NO_DATA = "INFO-000", "INFO-200"
# 키 오류(INFO-100)와 요청 형식 오류(ERROR-3xx)는 다시 해도 안 된다. 나머지 ERROR는 서버 쪽이다
_TEMPORARY = re.compile(r"ERROR-5\d\d")


def _hide_key(record: logging.LogRecord) -> bool:
    """urllib3는 요청 경로를 로그에 적는다. 경로에 든 인증키를 가린다."""
    message = record.getMessage()
    if f"/{SERVICE}/" in message:
        record.msg = re.sub(r"/api/[^/\s]+/", "/api/***/", message)
        record.args = ()
    return True


for _name in ("urllib3.connectionpool", "urllib3.connection"):
    logging.getLogger(_name).addFilter(_hide_key)


class FoodRecipes:
    def __init__(self, session: Session, key: str) -> None:
        self.session = session
        self._key = key

    @tracked("food_recipes.search")
    def search(self, ingredient: str) -> list[dict[str, str]]:
        """재료 이름이 들어간 레시피. [{seq, title, ingredients, steps}]."""
        name = re.sub(r"[/?#%&=\s]", "", ingredient)[:20]
        if not name:
            return []
        url = (
            f"{API}/{quote(self._key, safe='')}/{SERVICE}/json/1/{MAX_RESULTS}"
            f"/RCP_PARTS_DTLS={quote(name, safe='')}"
        )
        return retry_read(lambda: self._read(url))

    def _read(self, url: str) -> list[dict[str, str]]:
        try:
            response = self.session.get(url, timeout=TIMEOUT)
        except RequestException:  # 이 예외에는 키가 든 요청 주소가 있다
            raise RetryableError("레시피 DB에 연결할 수 없습니다") from None
        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableError(f"레시피 DB가 잠깐 안 됩니다 ({response.status_code})")
        if response.status_code != 200:
            raise RejectedError(f"레시피 DB 거절: {response.status_code}")
        try:
            body = response.json()[SERVICE]
            code = body["RESULT"]["CODE"]
            if not isinstance(code, str):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise RejectedError("레시피 DB 응답 형식이 다릅니다") from None
        if code == NO_DATA:
            return []
        if _TEMPORARY.fullmatch(code):
            raise RetryableError(f"레시피 DB가 잠깐 안 됩니다 ({code})")
        if code != OK:
            raise RejectedError(f"레시피 DB 거절: {code}")
        return [r for row in body.get("row") or [] if (r := _recipe(row))]


def _recipe(row: dict) -> dict[str, str] | None:
    if not isinstance(row, dict):
        return None
    seq, title = str(row.get("RCP_SEQ", "")).strip(), str(row.get("RCP_NM", "")).strip()
    ingredients = str(row.get("RCP_PARTS_DTLS", "")).strip()
    first, _, rest = ingredients.partition("\n")
    if rest and first.replace(" ", "") == title.replace(" ", ""):
        ingredients = rest.strip()  # 첫 줄은 요리 이름이다
    if not seq or not title or not ingredients:
        return None
    steps = []
    for n in range(1, STEPS + 1):
        line = str(row.get(f"MANUAL{n:02}", "")).strip()
        if line:
            steps.append(re.sub(r"[a-z]$", "", line))  # 끝의 a, b, c는 사진 표시다
    return {
        "seq": seq,
        "title": title[:100],
        "ingredients": ingredients[:1500],
        "steps": "\n".join(steps)[:2000],
    }


def open_food_recipes() -> FoodRecipes:
    """환경변수 FOOD_RECIPE_KEY로 만든다. 없으면 이 필터를 건너뛴다."""
    key = os.environ.get("FOOD_RECIPE_KEY", "").strip()
    if not key:
        raise LookupUnavailable("FOOD_RECIPE_KEY가 없습니다")
    return FoodRecipes(Session(), key)
