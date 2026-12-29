"""진짜 Supabase 대신, 열쇠를 직접 만들어 서명한 토큰으로 시험한다."""

import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from globee.core.auth import LoginUnavailable, login_from_env, supabase

KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())
PUBLIC = ECAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
JWKS = {"keys": [{**PUBLIC, "kid": "k1", "use": "sig", "alg": "ES256"}]}


def serve(body):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/auth/v1/.well-known/jwks.json"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


@pytest.fixture(scope="module")
def url():
    server, url = serve(JWKS)
    yield url
    server.shutdown()
    server.server_close()


def token(url, key=KEY, algorithm="ES256", **changes):
    claims = {
        "iss": f"{url}/auth/v1",
        "aud": "authenticated",
        "role": "authenticated",
        "is_anonymous": False,
        "sub": "user-1",
        "exp": int(time.time()) + 60,
    } | changes
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": "k1"})


def test_member_token_gives_user(url):
    assert supabase(f"{url}/")(token(url)) == "user-1"


def test_rs256_key_is_accepted():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    server, url = serve({"keys": [{**public, "kid": "k1", "alg": "RS256"}]})
    try:
        assert supabase(url)(token(url, key=key, algorithm="RS256")) == "user-1"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "bad",
    [
        {"is_anonymous": True},  # 익명 로그인
        {"is_anonymous": None},
        {"role": "anon"},
        {"role": "service_role"},
        {"aud": "anon"},
        {"iss": "supabase"},
        {"exp": int(time.time()) - 60},
        {"exp": None},
        {"sub": None},
        {"key": OTHER_KEY},
        {"key": "x" * 32, "algorithm": "HS256"},
        {"key": None, "algorithm": "none"},
    ],
)
def test_bad_token_is_refused(url, bad):
    assert supabase(url)(token(url, **bad)) is None


def test_project_without_public_keys_is_unavailable():
    """HS256 비밀 값을 쓰는 프로젝트는 열쇠 목록이 비어 있다."""
    server, url = serve({"keys": []})
    try:
        with pytest.raises(LoginUnavailable):
            supabase(url)(token(url))
    finally:
        server.shutdown()
        server.server_close()


def test_login_is_chosen_by_env():
    keycloak = {"KEYCLOAK_ISSUER": "http://localhost:8080/realms/globee"}
    supa = {"SUPABASE_URL": "https://ref.supabase.co"}
    assert login_from_env({}) is None
    assert login_from_env({"SUPABASE_URL": ""}) is None
    assert login_from_env(keycloak)[1] == keycloak["KEYCLOAK_ISSUER"]
    assert login_from_env(supa)[1] is None  # /docs에는 Keycloak 로그인 화면이 없다
    with pytest.raises(ValueError):
        login_from_env(keycloak | supa)


def test_supabase_url_must_be_https_unless_local():
    for url in ("http://localhost:54321", "http://127.0.0.1:54321"):
        assert login_from_env({"SUPABASE_URL": url})
    for url in ("http://ref.supabase.co", "http://localhost.evil.com", "ref.co"):
        with pytest.raises(ValueError):
            login_from_env({"SUPABASE_URL": url})
