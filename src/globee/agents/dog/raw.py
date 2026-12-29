"""매물 원문의 잠금. .env의 DOG_ENCRYPTION_KEY를 쓴다."""

import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

from globee.core.errors import RejectedError

GONE = "원문을 지웠어요. 글을 다시 넣어 주세요"


class Key:
    def __init__(self) -> None:
        secret = os.environ.get("DOG_ENCRYPTION_KEY", "")
        try:
            self._fernet = Fernet(secret)
        except ValueError:
            raise RejectedError("탐지견 암호화 키가 없거나 틀립니다") from None
        self.key_id = hashlib.sha256(secret.encode()).hexdigest()[:16]

    def columns(self, text: str) -> dict:
        """원문을 저장할 때 넣는 칸."""
        return {
            "raw_text_enc": self._fernet.encrypt(text.encode()),
            "key_id": self.key_id,
        }

    def read(self, data: bytes) -> str:
        try:
            return self._fernet.decrypt(data).decode()
        except InvalidToken:
            raise RejectedError("저장한 글을 풀 수 없습니다") from None


def raw_text(enc: bytes | None, plain: str | None) -> str:
    """저장한 원문. 암호화 전에 넣은 글은 그대로 읽고, 지웠으면 빈 글이다."""
    return Key().read(enc) if enc is not None else plain or ""
