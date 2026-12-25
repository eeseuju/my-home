"""요청에 담긴 토큰이 누구 것인지 확인한다. 어느 글로브의 주인인지는 api.py가 확인한다."""

import json
import secrets
from collections.abc import Callable

import jwt

# 토큰을 받아 사용자 ID를 돌려준다. 믿을 수 없는 토큰이면 None
CheckToken = Callable[[str], str | None]


class LoginUnavailable(Exception):
    """로그인 서버에 닿지 못해 토큰을 확인할 수 없다."""


def fixed_token(token: str, user: str) -> CheckToken:
    """로그인 서버 없이 개발할 때 쓴다. 이 토큰을 가진 사람을 user로 본다."""
    if len(token) < 32:
        raise ValueError("시험용 토큰은 32자 이상이어야 합니다")

    def check(sent: str) -> str | None:
        return user if secrets.compare_digest(sent.encode(), token.encode()) else None

    return check


def keycloak(issuer: str, audience: str) -> CheckToken:
    """issuer 예: http://localhost:8080/realms/globee"""
    issuer = issuer.rstrip("/")
    keys = jwt.PyJWKClient(f"{issuer}/protocol/openid-connect/certs", timeout=10)

    def check(sent: str) -> str | None:
        try:
            claims = jwt.decode(
                sent,
                keys.get_signing_key_from_jwt(sent),
                algorithms=["RS256"],  # 토큰이 스스로 적은 방식은 믿지 않는다
                audience=audience,
                issuer=issuer,
                leeway=30,  # 로그인 서버 시계가 조금 달라도 새 토큰을 받는다
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        # 로그인 서버가 꺼졌거나 엉뚱한 답을 했다. 토큰이 틀린 것과 구분한다
        except (
            jwt.PyJWKClientConnectionError,
            jwt.PyJWKSetError,
            json.JSONDecodeError,
        ):
            raise LoginUnavailable from None
        except jwt.PyJWTError:
            return None
        # 로그인 확인용 ID 토큰은 API에 쓸 수 없다
        return claims["sub"] if claims.get("typ") == "Bearer" else None

    return check
