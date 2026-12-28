import json

import pytest
from requests import ConnectTimeout, Response

from globee.adapters.google_sheets import MAX_ROWS, GoogleSheet, open_sheet
from globee.core import retry
from globee.core.errors import LookupUnavailable
from globee.core.toolcalls import collect_calls, summaries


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


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """진짜로 기다리지 않고 쉰 시간만 적는다."""
    slept = []
    monkeypatch.setattr("time.sleep", slept.append)
    return slept


TABLE = {"values": [["이름", " 종류 "], ["파스타집", "맛집"], [], ["국수집"]]}


def test_rows_use_the_first_line_as_names():
    session = FakeSession((200, TABLE))
    rows = GoogleSheet(session, "id").rows("관심 '목록'")
    assert rows == [{"이름": "파스타집", "종류": "맛집"}, {"이름": "국수집"}]
    assert "%27%27" in session.urls[0]  # 작은따옴표는 두 번 적는다


def test_tab_name_may_differ_only_in_spaces():
    titles = ["장소 수집함", "레시피 수집함"]
    tabs = {"sheets": [{"properties": {"title": t}} for t in titles]}
    session = FakeSession((400, {}), (200, tabs), (200, TABLE))
    assert len(GoogleSheet(session, "id").rows("장소수집함")) == 2
    session = FakeSession((400, {}), (200, tabs))
    with pytest.raises(LookupUnavailable):
        GoogleSheet(session, "id").rows("없는 탭")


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


@pytest.mark.parametrize("first", [ConnectTimeout, (429, {}), (503, {})])
def test_waits_before_reading_again(waits, first):
    GoogleSheet(FakeSession(first, first, (200, TABLE)), "id").rows("x")
    assert waits == list(retry.WAITS)


@pytest.mark.parametrize("extra", [0, 1])
def test_warns_without_content_when_rows_are_cut(caplog, extra):
    lines = [["이름"]] + [[f"비밀{n}"] for n in range(MAX_ROWS + extra)]
    session = FakeSession((200, {"values": lines}))

    rows = GoogleSheet(session, "id").rows("x")

    assert len(rows) == MAX_ROWS
    assert [r.levelname for r in caplog.records] == ["WARNING"] * extra
    assert "비밀" not in caplog.text


def test_reads_are_counted_without_tab_or_values():
    session = FakeSession((503, {}), (200, TABLE), (403, {}))
    sheet = GoogleSheet(session, "secret-id")
    with collect_calls() as box:
        sheet.rows("secret-tab")
        with pytest.raises(LookupUnavailable):
            sheet.rows("secret-tab")

    [row] = summaries(box)
    assert (row["tool"], row["calls"], row["failed"], row["read_retries"]) == (
        "sheets.rows",
        2,
        1,
        1,
    )
    assert "secret" not in str(row) and "파스타집" not in str(row)
