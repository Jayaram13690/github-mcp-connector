"""Unattended-agent flow over real HTTP: client_credentials -> machine JWT -> tool call."""

import base64
import json

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from auth import StoreMachineRegistry
from config import READ_TOOLSETS, Toolset
from main import create_app
from tests.conftest import FakeGitHub, make_settings

HEADERS = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
INSTALL_TOKEN = "ghs_INSTALLATIONTOKEN0123456789"


class FakeInstallationTokens:
    def __init__(self):
        self.requests = []

    async def token_for(self, principal):
        self.requests.append(principal)
        return INSTALL_TOKEN


def _rpc(method, params=None, id_=1):
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


def _payload(r):
    text = r.text
    if r.headers["content-type"].startswith("text/event-stream"):
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


@pytest.fixture
def env():
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    ).decode()
    settings = make_settings(
        enable_machine_auth=True, github_app_id="123", github_app_private_key=pem, machine_store_dir="unused",
        enable_issues_write=True,
    )
    registry = StoreMachineRegistry(MemoryStore())
    api = FakeGitHub({
        "/repos/o/r/issues/1": {"number": 1, "title": "t", "state": "open", "user": {"login": "a"}, "labels": []},
        "POST /repos/o/r/issues/1/comments": {"id": 5, "html_url": "u", "created_at": "t"},
    })
    installs = FakeInstallationTokens()
    app = create_app(settings, api=api, registry=registry, installation_tokens=installs)
    with TestClient(app, base_url="http://localhost:8000") as client:
        yield client, registry, api, installs


def token_for(client, client_id, secret, basic=False):
    if basic:
        auth = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
        return client.post("/oauth/machine-token", data={"grant_type": "client_credentials"}, headers={"authorization": f"Basic {auth}"})
    return client.post("/oauth/machine-token", data={"grant_type": "client_credentials", "client_id": client_id, "client_secret": secret})


def call(client, bearer, method, params=None, id_=1):
    return client.post("/mcp", json=_rpc(method, params, id_), headers={**HEADERS, "authorization": f"Bearer {bearer}"})


async def _make(registry, **kw):
    args = dict(owner="team", tenant_id="t1", installation_id=77, toolsets=None, repo_allowlist=["o/r"])
    args.update(kw)
    return await registry.create_client(**args)


@pytest.fixture
def make_client(env):
    import asyncio

    _, registry, *_ = env
    return lambda **kw: asyncio.get_event_loop_policy().new_event_loop().run_until_complete(_make(registry, **kw))


def test_client_credentials_then_tool_call_uses_installation_token(env, make_client):
    client, _, api, installs = env
    mc, secret = make_client()
    r = token_for(client, mc.client_id, secret)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "Bearer" and body["expires_in"] == 900
    assert r.headers["cache-control"] == "no-store"

    res = call(client, body["access_token"], "tools/call", {"name": "get_issue", "arguments": {"owner": "o", "repo": "r", "number": 1}})
    assert res.status_code == 200, res.text
    assert _payload(res)["result"]["structuredContent"]["number"] == 1
    assert api.calls[0][0] == INSTALL_TOKEN  # GitHub saw the installation token...
    assert body["access_token"] not in {c[0] for c in api.calls}  # ...never the MCP token
    assert installs.requests[0].installation_id == 77


def test_http_basic_credentials_accepted(env, make_client):
    client, *_ = env
    mc, secret = make_client()
    assert token_for(client, mc.client_id, secret, basic=True).status_code == 200


def test_bad_credentials_get_one_generic_401(env, make_client):
    client, registry, *_ = env
    mc, secret = make_client()
    responses = [
        token_for(client, mc.client_id, "wrong"),
        token_for(client, "mc_unknown", secret),
        client.post("/oauth/machine-token", data={"grant_type": "client_credentials"}),
    ]
    assert {r.status_code for r in responses} == {401}
    assert len({r.text for r in responses}) == 1  # no oracle for unknown id vs wrong secret
    assert secret not in "".join(r.text for r in responses)


def test_only_client_credentials_grant(env, make_client):
    client, *_ = env
    r = client.post("/oauth/machine-token", data={"grant_type": "password", "client_id": "x", "client_secret": "y"})
    assert r.status_code == 400 and r.json()["error"] == "unsupported_grant_type"


def test_failed_attempts_are_throttled(env, make_client):
    client, *_ = env
    statuses = [token_for(client, "mc_attacker", f"guess{i}").status_code for i in range(14)]
    assert statuses[:10] == [401] * 10 and 429 in statuses[10:]
    mc, secret = make_client()
    assert token_for(client, mc.client_id, secret).status_code == 429  # same source stays blocked


def test_service_key_works_as_static_bearer(env, make_client):
    import asyncio

    client, registry, api, _ = env
    mc, _ = make_client()
    key = asyncio.new_event_loop().run_until_complete(registry.create_service_key(mc.client_id))
    res = call(client, key, "tools/call", {"name": "get_issue", "arguments": {"owner": "o", "repo": "r", "number": 1}})
    assert res.status_code == 200 and api.calls[0][0] == INSTALL_TOKEN


def test_revoking_client_kills_issued_jwt_and_service_key_immediately(env, make_client):
    import asyncio

    client, registry, *_ = env
    mc, secret = make_client()
    jwt_token = token_for(client, mc.client_id, secret).json()["access_token"]
    key = asyncio.new_event_loop().run_until_complete(registry.create_service_key(mc.client_id))
    assert call(client, jwt_token, "tools/list").status_code == 200
    asyncio.new_event_loop().run_until_complete(registry.revoke_client(mc.client_id))
    assert call(client, jwt_token, "tools/list").status_code == 401
    assert call(client, key, "tools/list").status_code == 401
    assert token_for(client, mc.client_id, secret).status_code == 401


def test_machine_sees_only_granted_toolsets(env, make_client):
    client, *_ = env
    reader, rsecret = make_client()
    writer, wsecret = make_client(toolsets=[*READ_TOOLSETS, Toolset.ISSUES_WRITE])

    def tool_names(mc, secret):
        tok = token_for(client, mc.client_id, secret).json()["access_token"]
        return {t["name"] for t in _payload(call(client, tok, "tools/list"))["result"]["tools"]}

    assert "get_issue" in tool_names(reader, rsecret)
    assert "add_issue_comment" not in tool_names(reader, rsecret)
    assert "add_issue_comment" in tool_names(writer, wsecret)


def test_machine_write_call_over_http_with_idempotency(env, make_client):
    client, _, api, _ = env
    mc, secret = make_client(toolsets=[*READ_TOOLSETS, Toolset.ISSUES_WRITE])
    tok = token_for(client, mc.client_id, secret).json()["access_token"]
    args = {"owner": "o", "repo": "r", "number": 1, "body": "from agent", "idempotency_key": "agent-key-0001"}
    for i in range(2):
        res = call(client, tok, "tools/call", {"name": "add_issue_comment", "arguments": args}, i)
        assert res.status_code == 200 and not _payload(res)["result"].get("isError")
    assert [w[:3] for w in api.writes] == [(INSTALL_TOKEN, "POST", "/repos/o/r/issues/1/comments")]  # replayed once


def test_machine_cannot_reach_repos_outside_allowlist(env, make_client):
    client, _, api, _ = env
    mc, secret = make_client()
    tok = token_for(client, mc.client_id, secret).json()["access_token"]
    res = call(client, tok, "tools/call", {"name": "get_issue", "arguments": {"owner": "o", "repo": "secret-repo", "number": 1}})
    assert _payload(res)["result"]["isError"] is True
    assert api.calls == []


def test_user_path_still_challenges_and_metadata_unchanged(env):
    client, *_ = env
    r = client.post("/mcp", json=_rpc("tools/list"), headers=HEADERS)
    assert r.status_code == 401 and "resource_metadata" in r.headers["www-authenticate"]
    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta.get("registration_endpoint") is None


# ------------------------------------------------------- hardening regressions
@pytest.mark.parametrize("bad_id", ["__index__", "../x", "mc_", "MC_0123456789ABCDEF", "mc_" + "g" * 16, "a" * 3000])
def test_malformed_client_ids_get_401_not_500(env, bad_id):
    client, *_ = env
    r = client.post("/oauth/machine-token", data={"grant_type": "client_credentials", "client_id": bad_id, "client_secret": "x"})
    assert r.status_code == 401 and r.json() == {"error": "invalid_client"}


def test_dcr_still_absent_with_multiauth(env):
    client, *_ = env
    assert client.post("/register", json={"redirect_uris": ["http://localhost:1/callback"]}).status_code in {404, 405}
    assert client.get("/.well-known/oauth-authorization-server").json().get("registration_endpoint") is None


@pytest.mark.parametrize("foreign", ["ghp_" + "a" * 36, "ghu_" + "b" * 36, "github_pat_" + "c" * 40, "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig"])
def test_github_tokens_and_foreign_jwts_rejected_as_bearer_with_multiauth(env, foreign):
    client, *_ = env
    assert call(client, foreign, "tools/list").status_code == 401


def test_throttle_memory_is_bounded():
    from web.machine_token import FailureThrottle

    t = FailureThrottle()
    for i in range(25_000):
        t.record(f"id:probe-{i}")
    assert len(t._failures) <= 10_000
    assert not t.blocked("id:never-seen") and "id:never-seen" not in t._failures  # reads do not allocate
