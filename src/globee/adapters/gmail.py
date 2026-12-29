"""Gmail 읽기. 메일 목록, 본문, 첨부를 가져온다. 보내거나 고치지 않는다."""

import base64
import binascii
import html
from collections.abc import Iterator
from dataclasses import dataclass, field
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import quote

from requests import Session

from globee.adapters.google_login import get, open_google
from globee.core.errors import LookupUnavailable
from globee.core.toolcalls import tracked

API = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
MAX_MAILS = 200


@dataclass
class Attachment:
    name: str
    id: str = ""
    data: str = ""  # 작은 파일은 번호 없이 내용이 메일에 바로 들어 있다


@dataclass
class Mail:
    id: str
    sender: str  # 주소만. 소문자
    subject: str
    text: str  # 본문(글과 HTML). 링크를 찾는 데만 쓴다
    attachments: list[Attachment] = field(default_factory=list)
    name: str = ""  # 보낸 사람 이름
    preview: str = ""  # Gmail이 보여 주는 본문 앞부분


class Gmail:
    def __init__(self, session: Session) -> None:
        self.session = session

    @tracked("gmail.search")
    def search(self, query: str) -> list[str]:
        """검색어에 맞는 메일의 ID. 최신순."""
        found: list[str] = []
        page = ""
        while len(found) < MAX_MAILS:
            body = self._json(API, {"q": query, "maxResults": 100, "pageToken": page})
            found += [one["id"] for one in body.get("messages", [])]
            page = body.get("nextPageToken", "")
            if not page:
                break
        return found[:MAX_MAILS]

    @tracked("gmail.read")
    def read(self, mail_id: str) -> Mail:
        body = self._json(f"{API}/{quote(mail_id, safe='')}", {"format": "full"})
        payload = body.get("payload", {})
        headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
        name, address = parseaddr(headers.get("from", ""))
        mail = Mail(
            mail_id,
            address.lower(),
            headers.get("subject", ""),
            "",
            name=name,
            preview=html.unescape(body.get("snippet", "")),
        )
        texts = []
        for part in _parts(payload):
            data = part.get("body", {})
            if part.get("filename"):
                if data.get("attachmentId") or data.get("data"):
                    mail.attachments.append(
                        Attachment(
                            part["filename"],
                            data.get("attachmentId", ""),
                            data.get("data", ""),
                        )
                    )
            elif part.get("mimeType", "").startswith("text/") and "data" in data:
                texts.append(_decode(data["data"]).decode("utf-8", "replace"))
        mail.text = "\n".join(texts)
        return mail

    @tracked("gmail.attachment")
    def download(self, mail_id: str, attachment: Attachment, to: Path) -> None:
        url = f"{API}/{quote(mail_id, safe='')}/attachments/"
        data = attachment.data
        if attachment.id:
            body = self._json(url + quote(attachment.id, safe=""), {})
            data = body.get("data", "")
        to.write_bytes(_decode(data))

    def _json(self, url: str, params: dict) -> dict:
        response = get(self.session, url, params=params)
        if not response.ok:
            raise LookupUnavailable(f"Gmail 조회 거절: {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise LookupUnavailable("Gmail의 답을 읽을 수 없습니다") from None


def _parts(part: dict) -> Iterator[dict]:
    yield part
    for child in part.get("parts", []):
        yield from _parts(child)


def _decode(data: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (binascii.Error, ValueError):
        raise LookupUnavailable("Gmail의 답을 읽을 수 없습니다") from None


def open_gmail() -> Gmail:
    return Gmail(open_google())
