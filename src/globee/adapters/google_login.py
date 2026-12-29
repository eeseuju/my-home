"""내 구글 계정으로 로그인해 Gmail과 드라이브를 읽는다. 쓰기 권한은 받지 않는다.

서비스 계정은 개인 Gmail을 못 읽어서 따로 둔다.
로그인(브라우저가 열린다): uv run --env-file .env python -m globee.adapters.google_login
"""

import os
from pathlib import Path

from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from requests import RequestException, Response, Session

from globee.core import connections
from globee.core.errors import LookupUnavailable, RetryableError
from globee.core.retry import retry_read

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
]
READ_TIMEOUT = 30


class LoginNeeded(LookupUnavailable):
    """로그인한 적이 없거나 풀렸다. 사람이 다시 로그인해야 한다."""


def _client_file() -> Path:
    return Path(os.environ.get("GMAIL_OAUTH_FILE") or "secrets/gmail_oauth.json")


def _token_file() -> Path:
    return _client_file().with_name("gmail_token.json")


def logged_in() -> bool:
    return _token_file().exists()


def open_google() -> Session:
    # 다른 사람의 글로브에서는 여기서 ConnectionMissing으로 막힌다
    if connections.lookup("gmail") is not None:
        raise LookupUnavailable("Gmail은 주인의 로그인만 지원합니다")
    try:
        credentials = Credentials.from_authorized_user_file(str(_token_file()), SCOPES)
        if not credentials.valid:
            credentials.refresh(Request())
            _save(credentials)
    except (OSError, ValueError, RefreshError):
        raise LoginNeeded("구글 로그인이 필요합니다") from None
    except GoogleAuthError:
        raise LookupUnavailable("구글에 연결할 수 없습니다") from None
    return AuthorizedSession(credentials)


def get(session: Session, url: str, **kwargs) -> Response:
    """읽기만 한다. 잠깐 안 되는 것은 다시 시도하고, 나머지 거절은 응답 그대로 준다."""

    def once() -> Response:
        try:
            response = session.get(url, timeout=READ_TIMEOUT, **kwargs)
        except RefreshError:
            raise LoginNeeded("구글 로그인이 필요합니다") from None
        except (RequestException, GoogleAuthError):
            raise RetryableError("구글에 연결할 수 없습니다") from None
        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableError("구글이 잠깐 받지 않습니다")
        if response.status_code == 401:
            raise LoginNeeded("구글 로그인이 필요합니다")
        return response

    try:
        return retry_read(once)
    except RetryableError:
        raise LookupUnavailable("구글에 연결할 수 없습니다") from None


def _save(credentials: Credentials) -> None:
    """메일을 읽을 수 있는 값이라, 만들 때부터 본인만 열 수 있는 파일에 적는다."""
    path = _token_file()
    part = path.with_name(path.name + ".part")
    part.unlink(missing_ok=True)
    with os.fdopen(
        os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
        "w",
        encoding="utf-8",
    ) as file:
        file.write(credentials.to_json())
    part.replace(path)


def login() -> None:
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(_client_file()), SCOPES)
    _save(flow.run_local_server(port=0))


if __name__ == "__main__":
    login()
    print("로그인했어요. 이 창은 닫아도 돼요.")
