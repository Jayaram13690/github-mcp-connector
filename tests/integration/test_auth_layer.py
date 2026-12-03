"""Auth-layer behaviour that needs no real GitHub: verifier semantics and HTTP past auth."""

import json
import logging

import httpx2
import pytest
from fastmcp.server.auth import AccessToken, TokenVerifier
from starlette.testclient import TestClient

from auth import build_auth_provider
from main import create_app
from tests.conftest import CANARY_TOKEN, FakeGitHub, make_settings

HEADERS = {"content-type": "application/json", "accept": "application/json, text/event-stream"}


# --- GitHubProvider + GitHub App user tokens (no scopes) ------------------------------------
def _github_app_transport(seen: list[str]):
    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.url.path)
        if request.headers.get("authorization") != "Bearer ghu_apptoken":
            return httpx2.Response(401)
        if request.url.path == "/user":
            return httpx2.Response(200, json={"id": 4242, "login": "octocat", "name": "Octo", "email": "o@x.io"})
        return httpx2.Response(200, json=[])  # /user/repos: 200, and NO X-OAuth-Scopes header

    return httpx2.MockTransport(handler)


def test_provider_does_not_require_oauth_scopes():
    provider = build_auth_provider(make_settings())
    assert provider.required_scopes == []
    assert provider._token_validator.required_scopes == []


async def test_github_app_token_without_scopes_verifies_and_exposes_identity():
    seen: list[str] = []
    client = httpx2.AsyncClient(transport=_github_app_transport(seen))
    provider = build_auth_provider(make_settings(), http_client=client)

    access = await provider._token_validator.verify_token("ghu_apptoken")

    assert access is not None, "a scope-less GitHub App token must be accepted"
    assert access.token == "ghu_apptoken"  # tools receive the UPSTREAM token
    assert access.claims.get("login") == "octocat"
    assert str(access.claims.get("sub")) == "4242"
    assert await provider._token_validator.verify_token("ghp_wrong") is None


async def test_token_source_reads_identity_from_real_claims(monkeypatch):
    from auth import token_source as ts

    monkeypatch.setattr(
        ts, "get_access_token",
        lambda: AccessToken(token="ghu_x", client_id="c", scopes=[], claims={"sub": "4242", "login": "octocat"}),
    )
    caller = await ts.FastMCPTokenSource("tenant-1").current()
    assert (caller.principal.subject, caller.principal.tenant_id, caller.github_token) == ("4242", "tenant-1", "ghu_x")
    assert "ghu_x" not in repr(caller)


# --- HTTP past the auth layer, with a fake bearer verifier ------------------------------------
class StaticVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        if token != "test-token":
            return None
        return AccessToken(token=CANARY_TOKEN, client_id="c", scopes=[], claims={"sub": "1", "login": "octocat"})


def _rpc(method: str, params: dict, id_: int = 1) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params}


def _payload(response) -> dict:
    text = response.text
    if response.headers["content-type"].startswith("text/event-stream"):
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


@pytest.fixture
def authed(caplog):
    api = FakeGitHub({"/user": {"login": "octocat", "id": 1, "type": "User"}})
    app = create_app(
        make_settings(allowed_origins=["https://claude.ai"]), auth=StaticVerifier(), api=api
    )
    caplog.set_level(logging.INFO)
    with TestClient(app, base_url="http://localhost:8000") as client:
        yield client, api


def test_end_to_end_tool_call_over_http_uses_callers_token(authed):
    client, api = authed
    r = client.post(
        "/mcp", json=_rpc("tools/call", {"name": "get_me", "arguments": {}}),
        headers={**HEADERS, "authorization": "Bearer test-token"},
    )
    assert r.status_code == 200, r.text
    body = _payload(r)
    assert body["result"]["structuredContent"]["login"] == "octocat"
    assert api.calls[0][0] == CANARY_TOKEN


def test_lifespan_runs_once_across_requests(authed, caplog):
    client, _ = authed
    for i in range(3):
        client.post(
            "/mcp", json=_rpc("tools/call", {"name": "get_me", "arguments": {}}, i),
            headers={**HEADERS, "authorization": "Bearer test-token"},
        )
    records = [*caplog.get_records("setup"), *caplog.records]
    starts = [r for r in records if r.getMessage() == "server starting"]
    assert len(starts) == 1, "stateless HTTP must not re-run the app lifespan per request"


def test_bad_host_rejected_with_valid_token(authed):
    client, _ = authed
    r = client.post(
        "/mcp", json=_rpc("tools/list", {}),
        headers={**HEADERS, "authorization": "Bearer test-token", "host": "evil.example.com"},
    )
    assert r.status_code in {400, 403, 421}


def test_bad_origin_rejected_with_valid_token(authed):
    client, _ = authed
    r = client.post(
        "/mcp", json=_rpc("tools/list", {}),
        headers={**HEADERS, "authorization": "Bearer test-token", "origin": "https://evil.example.com"},
    )
    assert r.status_code in {400, 403}


def test_allowed_origin_accepted(authed):
    client, _ = authed
    r = client.post(
        "/mcp", json=_rpc("tools/list", {}),
        headers={**HEADERS, "authorization": "Bearer test-token", "origin": "https://claude.ai"},
    )
    assert r.status_code == 200


def test_own_origin_is_trusted_so_the_consent_page_can_post(authed):
    """Regression: the consent form POSTs with Origin == PUBLIC_BASE_URL; it was rejected as 'Forbidden Origin'."""
    client, _ = authed
    r = client.post(
        "/mcp", json=_rpc("tools/list", {}),
        headers={**HEADERS, "authorization": "Bearer test-token", "origin": "http://localhost:8000"},
    )
    assert r.status_code == 200


def test_consent_post_from_own_origin_passes_origin_guard_but_foreign_origin_does_not():
    app = create_app(make_settings(allowed_origins=[]), api=FakeGitHub())
    with TestClient(app, base_url="http://localhost:8000") as c:
        own = c.post("/consent?txn_id=nope", headers={"origin": "http://localhost:8000"}, data={})
        evil = c.post("/consent?txn_id=nope", headers={"origin": "https://evil.example.com"}, data={})
    assert own.status_code != 403 or "Forbidden Origin" not in own.text
    assert evil.status_code == 403 and "Forbidden Origin" in evil.text
