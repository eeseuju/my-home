"""공공데이터 대신 정해 둔 답을 돌려주는 가짜 HTTP. 어댑터는 진짜를 쓴다."""

import json
from datetime import date, timedelta
from xml.sax.saxutils import escape

import pytest
from requests import Response

from globee.adapters.public_data import PublicData

KEY = "secret-service-key"
LOT = {
    "admCd": "1111010100",
    "lnbrMnnm": "123",
    "lnbrSlno": "4",
    "buldMnnm": "7",
    "buldSlno": "0",
    "mtYn": "0",
    "emdNm": "OO동",
    "liNm": "",
}


def trade(price, jibun="123-4", area=49, built=2016, days_ago=60, **extra):
    day = date.today() - timedelta(days=days_ago)
    return {
        "dealYear": day.year,
        "dealMonth": day.month,
        "dealDay": day.day,
        "umdNm": "OO동",
        "jibun": jibun,
        "excluUseAr": area,
        "dealAmount": f"{price:,}",
        "buildYear": built,
        "dealingGbn": "중개거래",
        "cdealType": "",
    } | extra


def xml(items, total=None, code="000"):
    body = "".join(
        "<item>"
        + "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in item.items())
        + "</item>"
        for item in items
    )
    total = len(items) if total is None else total
    return (
        f"<response><header><resultCode>{code}</resultCode></header><body>"
        f"<items>{body}</items><totalCount>{total}</totalCount></body></response>"
    )


def response(content, status=200):
    made = Response()
    made.status_code = status
    made._content = content.encode()
    return made


class FakePublicHTTP:
    key = KEY
    trade = staticmethod(trade)
    response = staticmethod(response)

    def __init__(self):
        self.addresses = [LOT]
        self.trades = [trade(31000)]
        self.rents = []  # 전월세
        self.approved = ["20160315"]  # 건축물대장 사용승인일
        self.purposes = [("공동주택", "다세대주택")]  # 동마다 (주용도, 기타용도)
        self.broken = None  # 이 응답을 계속 돌려준다
        self.ledger_broken = None  # 건축물대장만 이 응답
        self.calls = []  # (무엇, 계약월)

    def get(self, url, params, timeout):
        name = url.rsplit("/", 1)[-1]
        self.calls.append((name, params.get("DEAL_YMD")))
        if self.broken is not None:  # 503 응답은 bool()이 False다
            return self.broken
        if "juso" in url:
            common = {"errorCode": "0", "totalCount": str(len(self.addresses))}
            return response(
                json.dumps({"results": {"common": common, "juso": self.addresses}})
            )
        if name == "getBrTitleInfo":
            if self.ledger_broken is not None:
                return self.ledger_broken
            # 동 수는 용도와 사용승인일 중 많은 쪽. 적은 쪽은 되풀이한다
            dongs = max(len(self.approved), len(self.purposes))
            items = [
                {"mainAtchGbCd": "0", "mainPurpsCdNm": p, "etcPurps": e}
                | (
                    {"useAprDay": self.approved[n % len(self.approved)]}
                    if self.approved
                    else {}
                )
                for n in range(dongs if self.purposes else 0)
                for p, e in [self.purposes[n % len(self.purposes)]]
            ]
            return response(xml(items, code="00"))
        items = [
            t
            for t in (self.rents if name.endswith("Rent") else self.trades)
            if f"{t['dealYear']}{t['dealMonth']:02}" == params["DEAL_YMD"]
        ]
        return response(xml(items))

    def data(self):
        return PublicData(self, KEY, "secret-juso-key", gap=0)


@pytest.fixture
def public():
    return FakePublicHTTP()
