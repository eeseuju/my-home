"""진짜 Keycloak 대신, 열쇠를 직접 만들어 서명한 토큰으로 시험한다."""

import json
import re
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from globee.core.api import create_app
from globee.core.auth import LoginUnavailable, keycloak
from globee.core.runner import Runner

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def issuer():
    public = {**RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "kid": "k1"}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/realms/globee/protocol/openid-connect/certs"
            self.send_response(200)
            self.end_headers()
            keys = [{**public, "use": "sig", "alg": "RS256"}]
            self.wfile.write(json.dumps({"keys": keys}).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/realms/globee"
    server.shutdown()
    server.server_close()


@pytest.fixture
def make_token(issuer):
    def _make(key=KEY, kid="k1", algorithm="RS256", **changes):
        claims = {
            "iss": issuer,
            "aud": ["globee-api", "account"],
            "sub": "user-1",
            "typ": "Bearer",
            "exp": int(time.time()) + 60,
        } | changes
        claims = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": kid})

    return _make


def test_good_token_gives_user(issuer, make_token):
    assert keycloak(issuer, "globee-api")(make_token()) == "user-1"
    assert keycloak(f"{issuer}/", "globee-api")(make_token()) == "user-1"


def test_small_clock_difference_is_allowed(issuer, make_token):
    token = make_token(iat=int(time.time()) + 20)
    assert keycloak(issuer, "globee-api")(token) == "user-1"


@pytest.mark.parametrize(
    "bad",
    [
        {"exp": int(time.time()) - 60},
        {"exp": None},
        {"aud": "account"},  # 다른 서비스에 쓰라고 만든 토큰
        {"aud": None},
        {"iss": "http://evil/realms/globee"},
        {"sub": None},
        {"sub": ""},
        {"typ": "ID"},
        {"typ": None},
        {"key": OTHER_KEY},
        {"kid": "unknown"},
        {"key": "x" * 32, "algorithm": "HS256"},
        {"key": None, "algorithm": "none"},
    ],
)
def test_bad_token_is_refused(issuer, make_token, bad):
    app = create_app(Runner([]), keycloak(issuer, "globee-api"))
    headers = {"Authorization": f"Bearer {make_token(**bad)}"}
    response = TestClient(app).get("/workspaces", headers=headers)
    assert (response.status_code, response.json()["code"]) == (401, "UNAUTHORIZED")


@pytest.mark.parametrize("junk", ["", "abc", "a.b.c", "한글"])
def test_junk_is_refused(issuer, junk):
    assert keycloak(issuer, "globee-api")(junk) is None


@pytest.mark.parametrize(
    "answer", [(500, b"{}"), (200, b"<html>"), (200, b"{}"), (200, b'{"keys": []}')]
)
def test_broken_login_server_is_not_unauthorized(make_token, answer):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(answer[0])
            self.end_headers()
            self.wfile.write(answer[1])

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(LoginUnavailable):
            keycloak(f"http://127.0.0.1:{server.server_port}", "globee-api")(
                make_token()
            )
    finally:
        server.shutdown()
        server.server_close()


def test_login_server_down_is_not_unauthorized(make_token):
    check = keycloak("http://127.0.0.1:9/realms/globee", "globee-api")
    with pytest.raises(LoginUnavailable):
        check(make_token())
    headers = {"Authorization": f"Bearer {make_token()}"}
    response = TestClient(create_app(Runner([]), check)).get(
        "/workspaces", headers=headers
    )
    assert (response.status_code, response.json()["code"]) == (503, "LOGIN_UNAVAILABLE")


def test_every_api_path_needs_login():
    app = create_app(Runner([]), lambda sent: None)
    client = TestClient(app)
    calls = [
        (
            method,
            re.sub(r"\{[^}]+\}", str(uuid4()), path.replace("{day}", "2026-01-01")),
        )
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    ]
    assert len(calls) == 51  # 주소를 늘리면 로그인 확인을 거는지 보고 이 수를 고친다
    for method, url in calls:
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            response = client.request(method, url, json={}, headers=headers)
            assert response.status_code == 401, (method, url)


@pytest.mark.parametrize(
    "login_url", [None, "", "http://localhost:8080/realms/globee/"]
)
def test_docs_login_follows_keycloak_setting(login_url):
    app = create_app(Runner([]), lambda sent: None, login_url=login_url)
    [scheme] = app.openapi()["components"]["securitySchemes"].values()
    if not login_url:
        assert scheme == {"type": "http", "scheme": "bearer"}
        assert app.swagger_ui_init_oauth is None
        return
    oidc = "http://localhost:8080/realms/globee/protocol/openid-connect"
    assert scheme["flows"]["authorizationCode"] == {
        "authorizationUrl": f"{oidc}/auth",
        "tokenUrl": f"{oidc}/token",
        "scopes": {},
    }
    assert app.swagger_ui_init_oauth == {
        "clientId": "globee-web",
        "usePkceWithAuthorizationCodeGrant": True,
    }


@pytest.mark.parametrize("login_url", [None, "http://localhost:8080/realms/globee"])
def test_only_bearer_token_reaches_the_check(login_url):
    seen = []
    app = create_app(Runner([]), lambda sent: seen.append(sent), login_url=login_url)
    client = TestClient(app)
    for header in ("Bearer abc", "Basic abc", "Bearer", "abc"):
        response = client.get("/workspaces", headers={"Authorization": header})
        assert response.status_code == 401
    assert seen == ["abc"]


def test_realm_allows_login_from_docs():
    path = Path(__file__).parents[2] / "infra/keycloak/globee-realm.json"
    realm = json.loads(path.read_text(encoding="utf-8"))
    assert realm["bruteForceProtected"] is True
    [client] = [c for c in realm["clients"] if c["clientId"] == "globee-web"]
    assert client["publicClient"] is True
    assert client["attributes"]["pkce.code.challenge.method"] == "S256"
    assert "http://localhost:8000/docs/oauth2-redirect" in client["redirectUris"]
    assert "http://localhost:8000" in client["webOrigins"]
    assert all("credentials" not in user for user in realm["users"])
