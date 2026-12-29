"""구글시트 읽기. Muse가 저장한 레시피와 관심 목록을 가져온다. 쓰지는 않는다."""

import logging
import os
from urllib.parse import quote

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials
from requests import RequestException, Response, Session

from globee.core import connections
from globee.core.errors import LookupUnavailable, RetryableError
from globee.core.retry import retry_read
from globee.core.toolcalls import tracked

SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
API = "https://sheets.googleapis.com/v4/spreadsheets"
READ_TIMEOUT = 10
MAX_ROWS = 1000
logger = logging.getLogger(__name__)


class GoogleSheet:
    def __init__(self, session: Session, sheet_id: str) -> None:
        self.session = session
        self.sheet_id = sheet_id

    @tracked("sheets.rows")
    def rows(self, tab: str) -> list[dict[str, str]]:
        """탭의 줄을 {열 이름: 값}으로 돌려준다. 첫 줄이 열 이름이다. 빈 줄은 뺀다.

        Muse가 탭 이름의 띄어쓰기를 바꾸기도 해서, 없으면 띄어쓰기만 다른 탭을 찾는다.
        """
        response = self._values(tab)
        if response.status_code == 400 and (other := self._same_tab(tab)):
            response = self._values(other)
        if not response.ok:  # 403: 시트를 공유하지 않음, 400: 탭 이름이 틀림
            raise LookupUnavailable(f"구글시트 조회 거절: {response.status_code}")
        return _read_table(response)

    def _same_tab(self, tab: str) -> str | None:
        url = f"{API}/{quote(self.sheet_id, safe='')}?fields=sheets.properties.title"
        response = self._get(url)
        try:
            names = [s["properties"]["title"] for s in response.json()["sheets"]]
        except (ValueError, KeyError, TypeError):
            return None
        want = "".join(tab.split())
        same = [n for n in names if n != tab and "".join(n.split()) == want]
        return same[0] if len(same) == 1 else None

    def _values(self, tab: str) -> Response:
        # 탭 이름의 작은따옴표는 두 번 적는다
        area = quote(
            "'" + tab.replace("'", "''") + f"'!A1:Z{MAX_ROWS + 2}", safe=""
        )  # 한 줄 더
        return self._get(f"{API}/{quote(self.sheet_id, safe='')}/values/{area}")

    def _get(self, url: str) -> Response:
        def once() -> Response:
            try:
                response = self.session.get(url, timeout=READ_TIMEOUT)
            except (RequestException, GoogleAuthError):
                raise RetryableError("구글시트를 읽을 수 없습니다") from None
            if response.status_code == 429 or response.status_code >= 500:
                raise RetryableError("구글시트를 읽을 수 없습니다")
            return response

        try:
            return retry_read(once)
        except RetryableError:
            raise LookupUnavailable("구글시트를 읽을 수 없습니다") from None


def _read_table(response: Response) -> list[dict[str, str]]:
    try:
        table = response.json().get("values", [])
        names = [str(name).strip() for name in table[0]] if table else []
        if len(table) > MAX_ROWS + 1:  # 첫 줄은 열 이름이다
            logger.warning("구글시트가 %d행을 넘어 뒤를 읽지 않았습니다", MAX_ROWS)
        found = [
            {
                name: str(value).strip()
                for name, value in zip(names, line, strict=False)
                if name
            }
            for line in table[1 : MAX_ROWS + 1]
        ]
    except (ValueError, TypeError, AttributeError):
        raise LookupUnavailable("구글시트의 내용을 읽을 수 없습니다") from None
    return [row for row in found if any(row.values())]


def open_sheet() -> GoogleSheet:
    """캘린더와 같은 서비스 계정을 쓴다. 시트를 그 계정 이메일에 '보기'로 공유해야 한다."""
    sheet_id = connections.lookup("google_sheet")
    try:
        credentials = Credentials.from_service_account_file(
            os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"], scopes=SCOPES
        )
        return GoogleSheet(
            AuthorizedSession(credentials), sheet_id or os.environ["GOOGLE_SHEET_ID"]
        )
    except (KeyError, OSError, ValueError):
        raise LookupUnavailable("구글시트 설정이 없거나 잘못됐습니다") from None
