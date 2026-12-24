import json

import pytest
from requests import ConnectTimeout, Response

from globee.adapters.google_sheets import GoogleSheet, open_sheet
from globee.core.errors import LookupUnavailable


class FakeSession:
    def __init__(self, *answers):
        self.answers, self.urls = list(answers), []

    def get(self, url, timeout):
        self.urls.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, type):
            raise answer
        status, body = answer
        response = Response()
        response.status_code = status
        response._content = json.dumps(body).encode()
        return response


TABLE = {"values": [["이름", " 종류 "], ["파스타집", "맛집"], [], ["국수집"]]}


def test_rows_use_the_first_line_as_names():
    session = FakeSession((200, TABLE))
    rows = GoogleSheet(session, "id").rows("관심 '목록'")
    assert rows == [{"이름": "파스타집", "종류": "맛집"}, {"이름": "국수집"}]
    assert "%27%27" in session.urls[0]  # 작은따옴표는 두 번 적는다


def test_empty_tab():
    assert GoogleSheet(FakeSession((200, {})), "id").rows("x") == []


def test_retries_then_gives_up():
    session = FakeSession(ConnectTimeout, (503, {}), (200, TABLE))
    assert len(GoogleSheet(session, "id").rows("x")) == 2
    session = FakeSession((429, {}), (500, {}), ConnectTimeout)
    with pytest.raises(LookupUnavailable):
        GoogleSheet(session, "id").rows("x")


def test_refused_is_not_retried():
    session = FakeSession((403, {}))
    with pytest.raises(LookupUnavailable):
        GoogleSheet(session, "id").rows("x")
    assert len(session.urls) == 1


def test_missing_settings(monkeypatch):
    monkeypatch.delenv("GOOGLE_SERVICE_ACCOUNT_FILE", raising=False)
    with pytest.raises(LookupUnavailable):
        open_sheet()
