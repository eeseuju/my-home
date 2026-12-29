"""요청에 담긴 토큰이 누구 것인지 확인한다. 어느 글로브의 주인인지는 api.py가 확인한다."""

import json
import secrets
from collections.abc import Callable, Mapping
from urllib.parse import urlsplit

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

    def user(claims: dict) -> str | None:
        # 로그인 확인용 ID 토큰은 API에 쓸 수 없다
        return claims["sub"] if claims.get("typ") == "Bearer" else None

    jwks = f"{issuer}/protocol/openid-connect/certs"
    return _signed(jwks, issuer, audience, ["RS256"], user)


def supabase(url: str) -> CheckToken:
    """url 예: https://<프로젝트>.supabase.co

    비대칭 서명 키를 쓰는 프로젝트만 된다. 예전 방식(HS256 비밀 값)은 공개 열쇠가 없어
    확인할 수 없고 503이 난다.
    """
    issuer = f"{url.rstrip('/')}/auth/v1"

    def user(claims: dict) -> str | None:
        # 익명 로그인도 role과 aud가 authenticated라서 is_anonymous로 가른다. 없어도 거절
        member = claims.get("role") == "authenticated"
        return claims["sub"] if member and claims.get("is_anonymous") is False else None

    jwks = f"{issuer}/.well-known/jwks.json"
    return _signed(jwks, issuer, "authenticated", ["ES256", "RS256"], user)


def login_from_env(env: Mapping[str, str]) -> tuple[CheckToken, str | None] | None:
    """(토큰 확인, /docs 로그인에 쓸 Keycloak 주소). 로그인 서버를 안 정했으면 None."""
    issuer, url = env.get("KEYCLOAK_ISSUER"), env.get("SUPABASE_URL")
    if issuer and url:
        raise ValueError("KEYCLOAK_ISSUER와 SUPABASE_URL 중 하나만 넣어 주세요")
    if issuer:
        return keycloak(issuer, audience="globee-api"), issuer
    if url:
        parts = urlsplit(url)
        local = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")
        if parts.scheme != "https" and not local:  # http면 공개 열쇠를 바꿔치기당한다
            raise ValueError("SUPABASE_URL은 https:// 주소여야 합니다")
        return supabase(url), None
    return None


def _signed(
    jwks: str,
    issuer: str,
    audience: str,
    algorithms: list[str],
    user: Callable[[dict], str | None],
) -> CheckToken:
    """로그인 서버의 공개 열쇠(jwks)로 서명을 확인하고, user가 사용자 ID를 고른다."""
    keys = jwt.PyJWKClient(jwks, timeout=10)

    def check(sent: str) -> str | None:
        try:
            claims = jwt.decode(
                sent,
                keys.get_signing_key_from_jwt(sent),
                algorithms=algorithms,  # 토큰이 스스로 적은 방식은 믿지 않는다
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
        return user(claims)

    return check
