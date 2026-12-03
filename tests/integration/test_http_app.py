import pytest
from starlette.testclient import TestClient

from main import create_app
from tests.conftest import FakeGitHub, make_settings

MCP_HEADERS = {"content-type": "application/json", "accept": "application/json, text/event-stream"}


@pytest.fixture
def client():
    app = create_app(make_settings(allowed_origins=["https://claude.ai"]), api=FakeGitHub())
    with TestClient(app, base_url="http://localhost:8000") as c:
        yield c


def test_health_is_public_and_minimal(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json().keys() == {"status", "version"}
    assert r.headers["x-request-id"]
    assert r.headers["cache-control"] == "no-store"


def test_readyz_without_redis_is_ready(client):
    assert client.get("/readyz").status_code == 200


def test_mcp_without_token_gets_401_with_resource_metadata(client):
    r = client.post("/mcp", json={}, headers=MCP_HEADERS)
    assert r.status_code == 401
    challenge = r.headers["www-authenticate"]
    assert challenge.startswith("Bearer")
    assert 'resource_metadata="http://localhost:8000/.well-known/oauth-protected-resource/mcp"' in challenge


def test_garbage_and_foreign_tokens_rejected(client):
    for token in ["garbage", "ghp_" + "a" * 36, "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig"]:
        r = client.post("/mcp", json={}, headers={**MCP_HEADERS, "authorization": f"Bearer {token}"})
        assert r.status_code == 401, token


def test_protected_resource_metadata_is_at_root_and_exact(client):
    r = client.get("/.well-known/oauth-protected-resource/mcp")
    assert r.status_code == 200
    assert r.json()["resource"] == "http://localhost:8000/mcp"


def test_no_dynamic_client_registration(client):
    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert "registration_endpoint" not in meta or meta["registration_endpoint"] is None
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert client.post("/register", json={"redirect_uris": ["http://localhost:1/callback"]}).status_code in {404, 405}


def test_oversized_body_rejected(client):
    r = client.post("/mcp", content=b"x" * 10, headers={**MCP_HEADERS, "content-length": str(5_000_000)})
    assert r.status_code == 413


def test_unsafe_request_id_replaced(client):
    r = client.get("/health", headers={"x-request-id": "bad id\twith spaces"})
    assert r.headers["x-request-id"] != "bad id\twith spaces"
    assert client.get("/health", headers={"x-request-id": "trace-1234567890"}).headers["x-request-id"] == "trace-1234567890"


def test_authorize_rejects_unregistered_client_and_foreign_redirect(client):
    r = client.get(
        "/authorize",
        params={
            "client_id": "unknown-client",
            "redirect_uri": "https://evil.example.com/cb",
            "response_type": "code",
            "code_challenge": "x" * 43,
            "code_challenge_method": "S256",
            "state": "s",
        },
        follow_redirects=False,
    )
    assert r.status_code in {400, 401, 403}
    assert "evil.example.com" not in r.headers.get("location", "")


def test_github_callback_route_matches_the_documented_callback_url(client):
    # GET with no params must reach the callback handler (error page), not 404: the path is what
    # the GitHub App's "Callback URL" must equal.
    assert client.get("/oauth/github/callback").status_code != 404
    assert client.get("/auth/callback").status_code == 404  # FastMCP's default is NOT used


def test_referrer_policy_lets_browsers_send_real_origin_on_same_origin_posts(client):
    """Regression: 'no-referrer' makes browsers send `Origin: null` on the consent form POST -> 403."""
    assert client.get("/health").headers["referrer-policy"] == "same-origin"


def test_origin_null_stays_rejected(client):
    r = client.post("/consent?txn_id=x", headers={"origin": "null"}, data={})
    assert r.status_code == 403 and "Forbidden Origin" in r.text
    own = client.post("/consent?txn_id=x", headers={"origin": "http://localhost:8000"}, data={})
    assert own.status_code != 403  # reaches the consent handler
