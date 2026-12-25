import logging

import pytest
from requests import ConnectionError as Disconnected

from globee.adapters.public_data import PublicData
from globee.core import retry
from globee.core.errors import RejectedError, RetryableError

KEY = "secret-service-key"
ITEM = (
    "<item><dealYear>2026</dealYear><dealMonth>6</dealMonth><dealDay>7</dealDay>"
    "<umdNm>OO동</umdNm><jibun>1-2</jibun><excluUseAr>49.5</excluUseAr>"
    "<dealAmount>12,300</dealAmount><buildYear></buildYear>"
    "<dealingGbn>직거래</dealingGbn><cdealType>O</cdealType></item>"
)


def page(items, total, code="000"):
    return (
        200,
        f"<response><header><resultCode>{code}</resultCode></header><body>"
        f"<items>{items}</items><totalCount>{total}</totalCount></body></response>",
    )


LIMITED = (
    "<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>22</returnReasonCode>"
    "</cmmMsgHeader></OpenAPI_ServiceResponse>"
)


class Fake:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def get(self, url, params, timeout):
        from requests import Response

        self.calls.append(params)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        made = Response()
        made.status_code, content = answer
        made._content = content.encode()
        return made


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(retry.time, "sleep", lambda seconds: None)


def public(*answers):
    fake = Fake(*answers)
    return PublicData(fake, KEY, "secret-juso", gap=0), fake


def test_reads_every_page_and_keeps_only_needed_fields():
    data, fake = public(page(ITEM, 2), page(ITEM, 2))
    got = data.trades("연립다세대", "11110", "202606")
    assert [call["pageNo"] for call in fake.calls] == [1, 2]
    assert got[0] == {
        "day": "2026-06-07",
        "dong": "OO동",
        "jibun": "1-2",
        "area": 49.5,
        "price": 12300,
        "floor": None,
        "built": 0,
        "direct": True,
        "cancelled": True,
    }


def test_no_trades_is_not_an_error():
    data, fake = public(page("", 0))
    assert data.trades("아파트", "11110", "202606") == []
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "trouble",
    [
        (429, ""),
        (503, ""),
        (200, ""),
        (200, LIMITED),
        Disconnected("url?serviceKey=" + KEY),
    ],
)
def test_short_trouble_is_read_again(trouble):
    data, fake = public(trouble, page("", 0))
    assert data.trades("오피스텔", "11110", "202606") == []
    assert len(fake.calls) == 2


def test_lasting_trouble_fails_without_leaking_key():
    data, fake = public(Disconnected("url?serviceKey=" + KEY))
    with pytest.raises(RetryableError) as caught:
        data.trades("아파트", "11110", "202606")
    assert len(fake.calls) == 3
    assert KEY not in str(caught.value) and caught.value.__suppress_context__


@pytest.mark.parametrize(
    "answer",
    [
        (200, "<html>"),
        (200, "not xml"),
        (403, ""),
        page("", 0, code="99"),
        page("<item></item>", 1),
        page("", 5),  # 5건이라면서 아무것도 안 준다
    ],
)
def test_broken_or_refused_is_not_tried_again(answer):
    data, fake = public(answer)
    with pytest.raises(RejectedError):
        data.trades("아파트", "11110", "202606")
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (
            '{"results":{"common":{"errorCode":"E0001","totalCount":"0"},"juso":null}}',
            1,
        ),
        ("<html>", 1),
        ('{"results":{"common":{"errorCode":"-999","totalCount":"0"},"juso":null}}', 3),
    ],
)
def test_address_search_errors(body, error):
    data, fake = public((200, body))
    with pytest.raises(RejectedError if error == 1 else RetryableError):
        data.search_address("OO동 1")
    assert len(fake.calls) == error


@pytest.mark.parametrize("code", ["E0006", "E0015"])
def test_address_that_juso_cannot_search_is_not_found(code):
    common = f'"errorCode":"{code}","totalCount":"0"'
    data, _ = public((200, f'{{"results":{{"common":{{{common}}},"juso":null}}}}'))
    assert data.search_address("OO동 1") == ([], 0)


def test_request_log_hides_key_and_address(caplog):
    caplog.set_level(logging.DEBUG)
    logging.getLogger("urllib3.connectionpool").debug(
        '%s "GET %s HTTP/1.1" 200',
        "https://business.juso.go.kr:443",
        "/addrlink/addrLinkApi.do?confmKey=secret&keyword=OO%EB%8F%99",
    )
    assert "secret" not in caplog.text and "keyword" not in caplog.text
    assert "addrLinkApi.do?***" in caplog.text


def test_rents_keep_lot_for_comparison():
    item = (
        "<item><dealYear>2026</dealYear><dealMonth>6</dealMonth><dealDay>7</dealDay>"
        "<umdNm>OO동</umdNm><jibun>1-2</jibun><excluUseAr>49.5</excluUseAr>"
        "<floor>-1</floor><deposit>12,300</deposit><monthlyRent>0</monthlyRent>"
        "<contractType>갱신</contractType></item>"
    )
    data, fake = public(page(item, 1))

    assert data.rents("오피스텔", "11110", "202606") == [
        {
            "day": "2026-06-07",
            "dong": "OO동",
            "jibun": "1-2",
            "area": 49.5,
            "floor": -1,
            "deposit": 12300,
            "rent": 0,
            "kind": "갱신",
        }
    ]


def test_buildings_keep_use():
    item = (
        "<item><useAprDay>20160315</useAprDay><mainAtchGbCd>0</mainAtchGbCd>"
        "<mainPurpsCdNm>공동주택</mainPurpsCdNm><etcPurps>다세대주택</etcPurps></item>"
    )
    data, _ = public(page(item, 1))
    assert data.buildings("11110", "10100", False, 1, 0) == [
        {"built": 2016, "main": True, "purpose": "공동주택", "etc": "다세대주택"}
    ]
