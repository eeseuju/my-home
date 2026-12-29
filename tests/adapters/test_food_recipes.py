import json
import logging

import pytest
from requests import ConnectTimeout, Response

from globee.adapters import food_recipes
from globee.adapters.food_recipes import FoodRecipes, open_food_recipes
from globee.core.errors import LookupUnavailable, RejectedError, RetryableError

KEY = "SECRET_RECIPE_KEY"


class FakeSession:
    def __init__(self, *answers):
        self.answers, self.urls = list(answers), []

    def get(self, url, timeout):
        self.urls.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, type):
            raise answer(f"GET {url}")
        status, body = answer
        response = Response()
        response.status_code = status
        response._content = json.dumps(body).encode()
        return response


def body(code, rows=None):
    found = {"total_count": str(len(rows or [])), "RESULT": {"CODE": code}}
    if rows is not None:
        found["row"] = rows
    return {"COOKRCP01": found}


ROW = {
    "RCP_SEQ": "28",
    "RCP_NM": "새우 두부 계란찜",
    "RCP_PARTS_DTLS": "새우두부계란찜\n연두부 75g, 달걀 30g",
    "MANUAL01": "1. 새우를 데친다.a",
    "MANUAL02": "2. 섞어서 찐다.b",
    "MANUAL03": "",
}


def test_search_reads_recipes_and_steps():
    session = FakeSession((200, body("INFO-000", [ROW, {"RCP_NM": "번호 없음"}])))
    [recipe] = FoodRecipes(session, KEY).search("두부 ")
    assert recipe == {
        "seq": "28",
        "title": "새우 두부 계란찜",
        "ingredients": "연두부 75g, 달걀 30g",
        "steps": "1. 새우를 데친다.\n2. 섞어서 찐다.",
    }
    assert session.urls[0].endswith(
        "/COOKRCP01/json/1/40/RCP_PARTS_DTLS=%EB%91%90%EB%B6%80"
    )


def test_no_data_is_an_empty_list():
    session = FakeSession((200, body("INFO-200")))
    assert FoodRecipes(session, KEY).search("용과") == []


def test_odd_names_are_not_sent():
    session = FakeSession()
    assert FoodRecipes(session, KEY).search(" /?# ") == []
    assert session.urls == []


def test_bad_key_is_rejected_without_showing_it():
    session = FakeSession((200, body("INFO-100")))
    with pytest.raises(RejectedError) as error:
        FoodRecipes(session, KEY).search("두부")
    assert KEY not in str(error.value)


def test_server_errors_are_read_again(waits):
    session = FakeSession(
        (500, {}), (200, body("ERROR-500")), (200, body("INFO-000", [ROW]))
    )
    assert len(FoodRecipes(session, KEY).search("두부")) == 1
    assert waits == [1, 3]


def test_connection_error_hides_the_key(waits):
    session = FakeSession(ConnectTimeout, ConnectTimeout, ConnectTimeout)
    with pytest.raises(RetryableError) as error:
        FoodRecipes(session, KEY).search("두부")
    assert KEY not in str(error.value)
    assert error.value.__cause__ is None


def test_log_hides_the_key():
    record = logging.LogRecord(
        "urllib3.connectionpool",
        logging.DEBUG,
        "",
        0,
        "GET /api/%s/COOKRCP01/json/1/10 200",
        (KEY,),
        None,
    )
    food_recipes._hide_key(record)
    assert KEY not in record.getMessage()


def test_open_without_key(monkeypatch):
    monkeypatch.delenv("FOOD_RECIPE_KEY", raising=False)
    with pytest.raises(LookupUnavailable):
        open_food_recipes()


@pytest.mark.parametrize("code", [None, 500])
def test_code_that_is_not_text_is_rejected(code):
    session = FakeSession((200, body(code)))
    with pytest.raises(RejectedError, match="응답 형식"):
        FoodRecipes(session, KEY).search("두부")
