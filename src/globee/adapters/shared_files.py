"""고객이 보낸 공유 링크에서 파일을 받는다. 읽기만 한다.

구글 드라이브, Dropbox, 네이버 메일 대용량 첨부만 된다.
"""

import re
from collections.abc import Callable
from email.message import Message
from pathlib import Path, PurePosixPath
from urllib.parse import (
    parse_qsl,
    quote,
    unquote,
    urlencode,
    urljoin,
    urlsplit,
    urlunsplit,
)

import requests
from requests import RequestException, Response, Session

from globee.adapters.google_login import get, open_google
from globee.core.errors import LookupUnavailable, RejectedError
from globee.core.toolcalls import tracked

DRIVE = "https://www.googleapis.com/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
TIMEOUT = 60
MAX_BYTES = 10 * 1024**3
CHUNK = 1024 * 1024
MAX_HOPS = 5
# 확장자가 붙어도 윈도우가 파일 이름으로 받지 않는 말
_RESERVED = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]) *(\.|$)", re.I)
_DRIVE_ID = re.compile(r"/(?:file/d|folders)/([\w-]{10,})")


class LinkClosed(RejectedError):
    """공유되지 않았거나 만료된 링크다."""


class SharedFiles:
    def __init__(self, google: Callable[[], Session], web: Session) -> None:
        self.google, self.web = google, web

    @tracked("shared.names")
    def names(self, link: str) -> list[str] | None:
        """링크에 든 파일 이름. 받아 보기 전에는 모르면 None.

        모르는 사람의 링크일 수 있어서 Dropbox에는 접속하지 않고 주소만 읽는다.
        """
        if naver_id(link):
            return None  # 주소에는 이름이 없고, 접속하면 받은 횟수로 센다
        if not drive_id(link):
            path = PurePosixPath(unquote(urlsplit(link).path))
            return [path.name] if path.suffix else None
        try:
            return [one["name"] for one in self._drive_files(self.google(), link)]
        except LinkClosed:
            return None

    @tracked("shared.download")
    def download(
        self, link: str, folder: Path, wanted: Callable[[str], bool]
    ) -> list[Path]:
        """링크의 파일 중 이름이 wanted에 맞는 것을 folder에 받는다."""
        if drive_id(link):
            return self._drive(link, folder, wanted)
        if is_dropbox(link):
            parts = urlsplit(link)
            query = {**dict(parse_qsl(parts.query)), "dl": "1"}
            url = urlunsplit(parts._replace(query=urlencode(query)))
            name = PurePosixPath(unquote(parts.path)).name
            return self._web("Dropbox", url, _dropbox_host, folder, wanted, name)
        if naver_id(link):
            return self._web("네이버", link, _naver_host, folder, wanted)
        raise RejectedError("받을 수 없는 링크입니다")

    def _drive(self, link: str, folder: Path, wanted) -> list[Path]:
        session = self.google()
        saved = []
        for one in self._drive_files(session, link):
            if not wanted(one["name"]):
                continue
            url = f"{DRIVE}/{quote(one['id'], safe='')}"
            params = {"alt": "media", "supportsAllDrives": "true"}
            with get(session, url, params=params, stream=True) as response:
                if not response.ok:
                    raise LinkClosed("드라이브 파일을 열 수 없습니다")
                saved.append(_save(response, folder, one["name"]))
        return saved

    def _drive_files(self, session: Session, link: str) -> list[dict]:
        """파일 하나, 또는 폴더 바로 안의 파일들."""
        first = self._drive_json(session, f"/{drive_id(link)}", "id,name,mimeType")
        if first.get("mimeType") != FOLDER:
            return [first]
        files: list[dict] = []
        more: dict[str, str] = {}
        while True:
            page = self._drive_json(
                session,
                "",
                "nextPageToken,files(id,name,mimeType)",
                q=f"'{first['id']}' in parents and trashed = false",
                pageSize=1000,
                includeItemsFromAllDrives="true",
                **more,
            )
            files += page.get("files", [])
            if not page.get("nextPageToken"):
                return files
            more = {"pageToken": page["nextPageToken"]}

    def _drive_json(self, session: Session, path: str, fields: str, **more) -> dict:
        params = {"fields": fields, "supportsAllDrives": "true", **more}
        response = get(session, DRIVE + path, params=params)
        if not response.ok:
            raise LinkClosed("드라이브 링크를 열 수 없습니다")
        return response.json()

    def _follow(self, url: str, ours: Callable[[str | None], bool]) -> Response:
        """넘겨주는 주소가 그 서비스일 때만 따라간다. 메일을 쓴 사람이 노트북이나
        집 안의 다른 주소로 접속하게 만들지 못한다."""
        for _ in range(MAX_HOPS):
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.port or not ours(parts.hostname):
                break
            response = self.web.get(
                url, stream=True, timeout=TIMEOUT, allow_redirects=False
            )
            if not response.is_redirect:
                return response
            url = urljoin(url, response.headers["Location"])
            response.close()
        raise LinkClosed("다른 곳으로 넘어가는 링크입니다")

    def _web(
        self,
        where: str,
        url: str,
        ours: Callable[[str | None], bool],
        folder: Path,
        wanted,
        name: str = "",
    ) -> list[Path]:
        """로그인 없이 받는 링크. 머리글에 파일 이름이 없으면 name을 쓴다."""
        try:
            with self._follow(url, ours) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    raise LookupUnavailable(f"{where}에 연결할 수 없습니다")
                # 비밀번호나 만료된 링크는 파일 대신 웹 화면이 온다
                html = "text/html" in response.headers.get("Content-Type", "")
                name = _file_name(response) or name
                if response.status_code != 200 or html or not name:
                    raise LinkClosed(f"{where} 링크를 열 수 없습니다")
                return [_save(response, folder, name)] if wanted(name) else []
        except RequestException:
            raise LookupUnavailable(f"{where}에 연결할 수 없습니다") from None


def drive_id(link: str) -> str | None:
    parts = urlsplit(link)
    if parts.scheme != "https" or parts.hostname != "drive.google.com":
        return None
    if found := _DRIVE_ID.search(parts.path):
        return found[1]
    value = dict(parse_qsl(parts.query)).get("id", "")
    return value if re.fullmatch(r"[\w-]{10,}", value) else None


def is_dropbox(link: str) -> bool:
    parts = urlsplit(link)
    return (
        parts.scheme == "https"
        and parts.hostname in ("www.dropbox.com", "dropbox.com")
        and parts.path.startswith(("/s/", "/sh/", "/scl/", "/t/"))
    )


def naver_id(link: str) -> str | None:
    """네이버 메일의 대용량 첨부 번호."""
    parts = urlsplit(link)
    if parts.scheme != "https" or parts.hostname != "bigfile.mail.naver.com":
        return None
    return dict(parse_qsl(parts.query)).get("fid") or None


def _naver_host(host: str | None) -> bool:
    return (host or "").endswith(".naver.com")


def _dropbox_host(host: str | None) -> bool:
    host = host or ""
    return host == "dropbox.com" or host.endswith(
        (".dropbox.com", ".dropboxusercontent.com")
    )


def _file_name(response: Response) -> str:
    message = Message()
    # requests는 머리글을 latin-1로 읽어서 한글 이름이 깨진다
    raw = response.headers.get("Content-Disposition", "")
    try:
        raw = raw.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    message["Content-Disposition"] = raw
    return message.get_filename() or ""


def safe_name(name: str, limit: int = 80) -> str:
    """윈도우 파일 이름으로 쓸 수 있게 고친다. 폴더를 벗어나는 글자도 여기서 없어진다."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if _RESERVED.match(cleaned):
        cleaned = f"_{cleaned}"
    stem, dot, end = cleaned.rpartition(".")
    if dot and len(end) <= 5:
        return f"{stem[: limit - len(end) - 1].strip(' .') or '파일'}.{end}"
    return cleaned[:limit].strip(" .") or "파일"


def free_path(folder: Path, name: str) -> Path:
    """같은 이름이 있으면 번호를 붙인다."""
    path = folder / safe_name(name)
    number = 2
    while path.exists():
        path = folder / f"{Path(safe_name(name)).stem} ({number}){Path(name).suffix}"
        number += 1
    return path


def _save(response: Response, folder: Path, name: str) -> Path:
    """다 받은 뒤에 이름을 붙인다. 끊긴 파일을 온전한 것으로 보지 않게 한다."""
    path = free_path(folder, name)
    part = path.with_name(path.name + ".part")
    size = 0
    try:
        with part.open("wb") as file:
            for chunk in response.iter_content(CHUNK):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise RejectedError("파일이 너무 큽니다")
                file.write(chunk)
    except RequestException:
        part.unlink(missing_ok=True)
        raise LookupUnavailable("파일을 받다가 끊겼습니다") from None
    except RejectedError:
        part.unlink(missing_ok=True)
        raise
    part.rename(path)
    return path


def open_shared_files() -> SharedFiles:
    return SharedFiles(open_google, requests.Session())
