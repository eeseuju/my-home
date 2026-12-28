import json
import logging

import pytest
from requests import ConnectTimeout, Response

from globee.adapters.food_tourism import FoodTourism, open_food_tourism
from globee.core.errors import LookupUnavailable


class FakeSession:
    """쪽 번호마다 정해 둔 답을 차례로 준다."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, params, timeout):
        self.asked.append(params["pageNo"])
        answer = self.pages[params["pageNo"]].pop(0)
        if isinstance(answer, type):
            raise answer("https://x/?serviceKey=secret")
        status, body = answer
        response = Response()
        response.status_code = status
        response._content = json.dumps(body).encode()
        return response


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)


def page(*ids, total=2001, code="00"):
    header = {"resultCode": code, "totalCount": total}
    return 200, {"header": header, "body": [{"RSTR_ID": i} for i in ids]}


def test_reads_every_page_in_order():
    session = FakeSession({"1": [page(1)], "2": [page(2)], "3": [page(3)]})
    rows = FoodTourism(session, "secret").rows("/rstr")
    assert [row["RSTR_ID"] for row in rows] == [1, 2, 3]


def test_retries_a_slow_page():
    session = FakeSession(
        {"1": [ConnectTimeout, (503, {}), page(1, total=1)]},
    )
    assert len(FoodTourism(session, "secret").rows("/rstr")) == 1


@pytest.mark.parametrize(
    "bad", [[(500, {})] * 3, [(200, {"header": {}})], [page()], [page(9, code="30")]]
)
def test_one_missing_page_fails_the_whole_read(bad):
    session = FakeSession({"1": [page(1)], "2": bad, "3": [page(3)]})
    with pytest.raises(LookupUnavailable) as error:
        FoodTourism(session, "secret").rows("/rstr")
    assert "secret" not in str(error.value)


def test_waits_when_blocked_then_gives_up():
    session = FakeSession({"1": [(429, {}), page(1, total=1)]})
    assert len(FoodTourism(session, "secret").rows("/rstr")) == 1
    session = FakeSession({"1": [(429, {})] * 4})
    with pytest.raises(LookupUnavailable):
        FoodTourism(session, "secret").rows("/rstr")
    assert len(session.asked) == 4  # 끝없이 부르지 않는다


def test_token_is_required(monkeypatch):
    monkeypatch.delenv("SEOUL_FOOD_API_TOKEN", raising=False)
    with pytest.raises(LookupUnavailable):
        open_food_tourism()


def test_token_is_hidden_in_logs():
    logger = logging.getLogger("urllib3.connectionpool")
    record = logger.makeRecord(
        logger.name, 10, "", 0, "GET /rstr?serviceKey=secret&pageNo=1", (), None
    )
    logger.filter(record)
    assert "secret" not in record.getMessage()
