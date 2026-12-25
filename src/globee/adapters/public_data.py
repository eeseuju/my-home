"""주소 검색(JUSO), 매매 실거래가, 건축물대장 표제부. 읽기만 한다.

키와 주소는 요청 주소(query)에 들어간다. 그래서 오류 문구와 로그에 요청 주소를 남기지 않는다.
"""

import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import unquote

from requests import RequestException, Response, Session

from globee.core.errors import RejectedError, RetryableError
from globee.core.retry import retry_read
from globee.core.toolcalls import tracked

JUSO_URL = "https://business.juso.go.kr/addrlink/addrLinkApi.do"
DATA_URL = "https://apis.data.go.kr/1613000"
TRADE_APIS = {
    "연립다세대": "RTMSDataSvcRHTrade2",
    "아파트": "RTMSDataSvcAptTradeDev",
    "오피스텔": "RTMSDataSvcOffiTrade",
}
RENT_APIS = {
    "연립다세대": "RTMSDataSvcRHRent",
    "아파트": "RTMSDataSvcAptRent",
    "오피스텔": "RTMSDataSvcOffiRent",
}
TIMEOUT = 10
GAP = 2.0  # 초. 6개를 동시에 부르면 429가 났고, 2초 간격은 48번 모두 통과했다
PAGE_SIZE = 1000
# 공공데이터포털 오류 코드 중 잠깐 안 되는 것: 앱 오류, HTTP 오류, 시간 초과, 요청 과다
_TEMPORARY = {"01", "04", "05", "22"}
# JUSO 오류 중 검색어(주소) 때문인 것. 키(E0001, E0014)와 시스템(-999) 오류는 뺀다
# 출처: https://business.juso.go.kr/jst/jstRoadNmAddrApiSearch 의 에러코드 표
_BAD_KEYWORD = {f"E00{n:02}" for n in (5, 6, 8, 9, 10, 11, 12, 13, 15)}


def _hide_query(record: logging.LogRecord) -> bool:
    """urllib3는 요청 경로를 로그에 적는다. 키와 주소가 든 query를 가린다."""
    message = record.getMessage()
    if "serviceKey=" in message or "confmKey=" in message:
        record.msg = re.sub(r"\?[^\s\"']+", "?***", message)
        record.args = ()
    return True


for _name in ("urllib3.connectionpool", "urllib3.connection"):
    logging.getLogger(_name).addFilter(_hide_query)


class PublicData:
    def __init__(
        self, session: Session, service_key: str, juso_key: str, gap: float = GAP
    ) -> None:
        self.session = session
        self._service_key = service_key
        self._juso_key = juso_key
        self.gap = gap
        self._last = 0.0

    @tracked("public_data.search_address")
    def search_address(self, keyword: str) -> tuple[list[dict], int]:
        """(JUSO 결과, 전체 건수)."""

        def read() -> tuple[list[dict], int]:
            response = self._get(
                JUSO_URL,
                {
                    "confmKey": self._juso_key,
                    "keyword": re.sub(r"[%=<>\[\]]", " ", keyword),
                    "resultType": "json",
                    "currentPage": 1,
                    "countPerPage": 100,
                },
            )
            try:
                results = response.json()["results"]
                code = results["common"]["errorCode"]
                total = int(results["common"]["totalCount"])
                found = results["juso"] or []
            except (ValueError, KeyError, TypeError):
                raise RejectedError("주소 검색 응답 형식이 다릅니다") from None
            if code == "-999":  # 시스템 오류
                raise RetryableError("주소 검색이 잠깐 안 됩니다")
            if code in _BAD_KEYWORD:  # 못 찾은 것과 같다
                return [], 0
            if code != "0":
                raise RejectedError(f"주소 검색 거절: {code}")
            return found, total

        return retry_read(read)

    @tracked("public_data.trades")
    def trades(self, house_type: str, lawd_cd: str, ym: str) -> list[dict]:
        """한 달치 매매. 판정에 쓰는 칸만 남긴다. 0건은 오류가 아니다."""
        api = TRADE_APIS[house_type]
        items = self._items(f"{api}/get{api}", {"LAWD_CD": lawd_cd, "DEAL_YMD": ym})
        try:
            return [
                {
                    "day": f"{int(i['dealYear'])}-{int(i['dealMonth']):02}"
                    f"-{int(i['dealDay']):02}",
                    "dong": i["umdNm"],
                    "jibun": i.get("jibun", ""),
                    "area": float(i["excluUseAr"]),
                    "price": int(i["dealAmount"].replace(",", "")),
                    "floor": _floor(i),
                    "built": int(i.get("buildYear") or 0),
                    "direct": i.get("dealingGbn") == "직거래",
                    "cancelled": i.get("cdealType") == "O",
                }
                for i in items
            ]
        except (ValueError, KeyError):
            raise RejectedError("실거래가 응답 형식이 다릅니다") from None

    @tracked("public_data.rents")
    def rents(self, house_type: str, lawd_cd: str, ym: str) -> list[dict]:
        """한 달치 전월세. 번지는 같은 건물끼리 견주는 데만 쓰고 화면에는 내지 않는다."""
        api = RENT_APIS[house_type]
        items = self._items(f"{api}/get{api}", {"LAWD_CD": lawd_cd, "DEAL_YMD": ym})
        try:
            return [
                {
                    "day": f"{int(i['dealYear'])}-{int(i['dealMonth']):02}"
                    f"-{int(i['dealDay']):02}",
                    "dong": i["umdNm"],
                    "jibun": i.get("jibun", ""),
                    "area": float(i["excluUseAr"]),
                    "floor": _floor(i),
                    "deposit": int(i["deposit"].replace(",", "")),
                    "rent": int(i["monthlyRent"].replace(",", "")),
                    "kind": i.get("contractType", ""),  # 신규, 갱신, 빈 글
                }
                for i in items
            ]
        except (ValueError, KeyError):
            raise RejectedError("실거래가 응답 형식이 다릅니다") from None

    @tracked("public_data.buildings")
    def buildings(
        self, lawd_cd: str, bjdong_cd: str, mountain: bool, bun: int, ji: int
    ) -> list[dict]:
        """건축물대장 표제부의 (사용승인 연도, 주건축물 여부, 주용도, 기타용도)."""
        items = self._items(
            "BldRgstHubService/getBrTitleInfo",
            {
                "sigunguCd": lawd_cd,
                "bjdongCd": bjdong_cd,
                "platGbCd": "1" if mountain else "0",
                "bun": f"{bun:04}",
                "ji": f"{ji:04}",
            },
        )
        return [
            {
                "built": int(day[:4])
                if (day := i.get("useAprDay", ""))[:4].isdigit()
                else None,
                "main": i.get("mainAtchGbCd", "0") == "0",
                "purpose": i.get("mainPurpsCdNm", ""),
                "etc": i.get("etcPurps", ""),
            }
            for i in items
        ]

    def _items(self, path: str, params: dict) -> list[dict[str, str]]:
        """모든 쪽의 item."""
        items: list[dict[str, str]] = []
        page = 1
        while True:
            got, total = retry_read(lambda: self._page(path, params, page))
            items += got
            if len(items) >= total:
                return items
            if not got:  # 일부만 받고 판정하지 않는다
                raise RejectedError("공공데이터를 끝까지 받지 못했습니다")
            page += 1

    def _page(
        self, path: str, params: dict, page: int
    ) -> tuple[list[dict[str, str]], int]:
        response = self._get(
            f"{DATA_URL}/{path}",
            {
                "serviceKey": self._service_key,
                **params,
                "pageNo": page,
                "numOfRows": PAGE_SIZE,
            },
        )
        root = _xml(response)
        code = root.findtext(".//resultCode") if root is not None else None
        if root is None or code not in ("00", "000"):
            raise RejectedError(f"공공데이터 응답 오류: {code or '형식이 다름'}")
        try:
            total = int(root.findtext(".//totalCount", ""))
        except ValueError:
            raise RejectedError("공공데이터 응답 형식이 다릅니다") from None
        return [
            {e.tag: (e.text or "").strip() for e in item} for item in root.iter("item")
        ], total

    def _get(self, url: str, params: dict) -> Response:
        time.sleep(max(0.0, self._last + self.gap - time.monotonic()))
        try:
            response = self.session.get(url, params=params, timeout=TIMEOUT)
        except RequestException:  # 이 예외에는 키와 주소가 든 요청 주소가 있다
            raise RetryableError("공공데이터에 연결할 수 없습니다") from None
        finally:
            self._last = time.monotonic()
        root = _xml(response)
        reason = root.findtext(".//returnReasonCode") if root is not None else None
        status = response.status_code
        # 건축물대장은 가끔 200에 빈 본문을 준다. 깨진 응답이 아니라 일시 장애다
        empty = status == 200 and not response.content.strip()
        if status == 429 or status >= 500 or reason in _TEMPORARY or empty:
            raise RetryableError(f"공공데이터가 잠깐 안 됩니다 ({status})")
        if status != 200 or reason:
            raise RejectedError(f"공공데이터 거절: {status} {reason or ''}".strip())
        return response


def _floor(item: dict[str, str]) -> int | None:
    text = item.get("floor", "")
    return int(text) if text.lstrip("-").isdigit() else None


def _xml(response: Response) -> ET.Element | None:
    try:
        return ET.fromstring(response.content)
    except ET.ParseError:
        return None


def open_public_data() -> PublicData:
    """환경변수(DATA_GO_KR_SERVICE_KEY, JUSO_CONFM_KEY)로 만든다."""
    return PublicData(
        Session(),
        unquote(os.environ["DATA_GO_KR_SERVICE_KEY"]),
        os.environ["JUSO_CONFM_KEY"],
    )
