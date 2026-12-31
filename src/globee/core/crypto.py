"""원문과 연결 값을 잠그는 Fernet 열쇠 열기."""

from cryptography.fernet import Fernet


def fernet(secret: str, error: Exception) -> Fernet:
    """secret이 열쇠 모양이 아니면 부르는 쪽의 오류를 낸다."""
    try:
        return Fernet(secret)
    except ValueError:
        raise error from None
