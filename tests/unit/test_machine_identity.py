import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from key_value.aio.stores.memory import MemoryStore

from auth import GitHubAppInstallationTokens, MachineJWTVerifier, MachineTokenIssuer, ServiceKeyVerifier
from auth.app_jwt import PemAppJwtSigner
from auth.machine_clients import MAX_LIFETIME_DAYS, StoreMachineRegistry
from auth.machine_tokens import PRINCIPAL_CLAIM, derive_key
from auth.permissions import permissions_for
from auth.token_source import principal_from_access_token
from config import READ_TOOLSETS, Toolset
from github.errors import GitHubError
from policy import Principal, PrincipalType
from tests.conftest import FakeGitHub

SIGNING = "s" * 40
AUD = "http://localhost:8000/mcp"


@pytest.fixture
def registry():
    return StoreMachineRegistry(MemoryStore())


@pytest.fixture
def issuer():
    return MachineTokenIssuer(SIGNING, "http://localhost:8000", AUD, 900)


async def make_client(registry, **kw):
    args = dict(owner="team", tenant_id="t1", installation_id=77, toolsets=None, repo_allowlist=["Org/Api"])
    args.update(kw)
    return await registry.create_client(**args)


# ---------------------------------------------------------------- registry
async def test_secret_is_stored_hashed_and_authenticates(registry):
    client, secret = await make_client(registry)
    assert secret not in client.model_dump_json()
    assert (await registry.authenticate(client.client_id, secret)).client_id == client.client_id
    assert await registry.authenticate(client.client_id, "wrong") is None
    assert await registry.authenticate("mc_unknown", secret) is None


async def test_defaults_are_read_only_and_repos_lowercased(registry):
    client, _ = await make_client(registry)
    assert set(client.toolsets) == READ_TOOLSETS
    assert client.repo_allowlist == ["org/api"]


@pytest.mark.parametrize("repos", [[], ["noslash"], ["a/b", "other/c"], ["a/b/c"]])
async def test_invalid_allowlists_rejected(registry, repos):
    with pytest.raises(ValueError):
        await make_client(registry, repo_allowlist=repos)


async def test_lifetime_capped_at_90_days(registry):
    with pytest.raises(ValueError):
        await make_client(registry, days=MAX_LIFETIME_DAYS + 1)


async def test_expired_and_revoked_clients_cannot_authenticate(registry, monkeypatch):
    client, secret = await make_client(registry, days=1)
    monkeypatch.setattr(time, "time", lambda: client.expires_at + 5)
    assert await registry.authenticate(client.client_id, secret) is None
    monkeypatch.undo()
    assert await registry.authenticate(client.client_id, secret)
    assert await registry.revoke_client(client.client_id)
    assert await registry.authenticate(client.client_id, secret) is None
    assert await registry.list_clients() == []


async def test_rotation_invalidates_old_secret(registry):
    client, old = await make_client(registry)
    new = await registry.rotate_secret(client.client_id)
    assert await registry.authenticate(client.client_id, old) is None
    assert await registry.authenticate(client.client_id, new)


async def test_service_key_lifecycle(registry):
    client, _ = await make_client(registry)
    key = await registry.create_service_key(client.client_id, days=30)
    assert key.startswith("ghmcp_sk_")
    assert (await registry.authenticate_service_key(key)).client_id == client.client_id
    assert await registry.authenticate_service_key(key + "x") is None
    assert await registry.authenticate_service_key("ghmcp_sk_nope.nope") is None
    assert await registry.authenticate_service_key("ghp_" + "a" * 36) is None
    await registry.revoke_client(client.client_id)  # revoking the client kills its keys
    assert await registry.authenticate_service_key(key) is None


async def test_service_key_cannot_outlive_client(registry):
    client, _ = await make_client(registry, days=2)
    key_id = (await registry.create_service_key(client.client_id, days=90)).split(".")[0][len("ghmcp_sk_"):]
    record = await registry._store.get(key_id, collection="service_keys")
    assert record["expires_at"] <= client.expires_at


# ------------------------------------------------------------ machine JWTs
async def test_issue_verify_roundtrip_and_claims_come_from_registry(registry, issuer):
    client, _ = await make_client(registry, toolsets=[Toolset.ISSUES])
    access = await MachineJWTVerifier(issuer, registry).verify_token(issuer.issue(client))
    assert access.claims[PRINCIPAL_CLAIM] == "machine"
    principal = principal_from_access_token(access, "ignored")
    assert principal.type is PrincipalType.MACHINE
    assert principal.toolsets == frozenset({Toolset.ISSUES})
    assert principal.repo_allowlist == frozenset({"org/api"}) and principal.installation_id == 77
    assert principal.tenant_id == "t1"


async def test_registry_edits_apply_to_already_issued_tokens(registry, issuer):
    client, _ = await make_client(registry, toolsets=[Toolset.ISSUES, Toolset.ISSUES_WRITE])
    token = issuer.issue(client)
    await registry._save(client.model_copy(update={"toolsets": [Toolset.ISSUES]}))  # admin removes write
    access = await MachineJWTVerifier(issuer, registry).verify_token(token)
    assert "issues_write" not in access.claims["toolsets"]


async def test_revoked_client_token_rejected_immediately(registry, issuer):
    client, _ = await make_client(registry)
    token = issuer.issue(client)
    await registry.revoke_client(client.client_id)
    assert await MachineJWTVerifier(issuer, registry).verify_token(token) is None


async def test_machine_verifier_rejects_forgeries(registry, issuer):
    client, _ = await make_client(registry)
    verifier = MachineJWTVerifier(issuer, registry)
    now = int(time.time())
    base = {"iss": "http://localhost:8000", "aud": AUD, "sub": f"client:{client.client_id}", "typ": "machine",
            "iat": now, "exp": now + 600, "jti": "x"}
    key = derive_key(SIGNING, "machine-jwt")
    assert await verifier.verify_token(jwt.encode(base, key, algorithm="HS256"))  # control: valid

    cases = {
        "wrong key": jwt.encode(base, b"k" * 32, algorithm="HS256"),
        "user-token key reuse": jwt.encode(base, SIGNING.encode(), algorithm="HS256"),
        "wrong audience": jwt.encode({**base, "aud": "https://other/mcp"}, key, algorithm="HS256"),
        "wrong issuer": jwt.encode({**base, "iss": "https://evil"}, key, algorithm="HS256"),
        "expired": jwt.encode({**base, "exp": now - 10}, key, algorithm="HS256"),
        "not machine typ": jwt.encode({**base, "typ": "user"}, key, algorithm="HS256"),
        "unknown client": jwt.encode({**base, "sub": "client:mc_nope"}, key, algorithm="HS256"),
        "alg none": jwt.encode(base, None, algorithm="none"),
        "garbage": "not.a.jwt",
    }
    for name, token in cases.items():
        assert await verifier.verify_token(token) is None, name


async def test_service_key_verifier(registry):
    client, _ = await make_client(registry)
    key = await registry.create_service_key(client.client_id)
    verifier = ServiceKeyVerifier(registry)
    access = await verifier.verify_token(key)
    assert access.claims[PRINCIPAL_CLAIM] == "machine"
    assert await verifier.verify_token("garbage") is None


# ------------------------------------------------------------- permissions
def test_permissions_least_privilege_and_max_level_wins():
    assert permissions_for({Toolset.ISSUES}) == {"metadata": "read", "issues": "read"}
    merged = permissions_for({Toolset.REPOS, Toolset.REPOS_WRITE, Toolset.ISSUES})
    assert merged["contents"] == "write" and merged["issues"] == "read"
    assert "actions" not in merged


def test_pull_request_writes_request_contents_write_for_update_branch():
    # GitHub docs: a GitHub App calling update-branch "must also have permissions to write the contents of the head repository".
    assert permissions_for({Toolset.PULL_REQUESTS_WRITE}) == {"pull_requests": "write", "contents": "write"}


# ------------------------------------------------------ installation tokens
def pem() -> tuple[str, object]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode(), key.public_key()


def machine_principal(**kw):
    base = dict(
        toolsets=frozenset({Toolset.ISSUES, Toolset.ISSUES_WRITE}),
        repo_allowlist=frozenset({"org/api", "org/web"}),
        installation_id=77,
    )
    base.update(kw)
    return Principal(PrincipalType.MACHINE, "t1", "client:mc_1", **base)


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def install_api(expires_in=3600, clock=None):
    clock = clock or Clock()
    api = FakeGitHub()
    from datetime import UTC, datetime

    def respond(*_):
        exp = datetime.fromtimestamp(clock.now + expires_in, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"token": f"ghs_{len(api.writes)}", "expires_at": exp}

    api.responses = {}
    orig = api.send_json

    async def send_json(token, method, path, body=None):
        await orig(token, method, path, body)
        return respond()

    api.send_json = send_json
    return api, clock


async def test_installation_token_request_is_least_privilege_and_app_jwt_is_valid():
    private, public = pem()
    api, clock = install_api()
    tokens = GitHubAppInstallationTokens("12345", PemAppJwtSigner(private), api, clock=clock)
    token = await tokens.token_for(machine_principal())

    assert token.startswith("ghs_")
    app_jwt, method, path, body = api.writes[0]
    assert (method, path) == ("POST", "/app/installations/77/access_tokens")
    assert body["repositories"] == ["api", "web"]  # names only, from the allowlist
    assert body["permissions"] == {"metadata": "read", "issues": "write"}
    claims = jwt.decode(app_jwt, public, algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False})
    assert claims["iss"] == "12345" and claims["exp"] - clock.now <= 600


async def test_installation_token_cached_then_refreshed_before_expiry():
    private, _ = pem()
    api, clock = install_api(expires_in=3600)
    tokens = GitHubAppInstallationTokens("1", PemAppJwtSigner(private), api, clock=clock)
    first = await tokens.token_for(machine_principal())
    assert await tokens.token_for(machine_principal()) == first and len(api.writes) == 1
    clock.now += 3600 - 200  # inside the 5-minute refresh buffer
    assert await tokens.token_for(machine_principal()) != first and len(api.writes) == 2


async def test_installation_token_single_flight_and_per_scope_cache():
    import asyncio

    private, _ = pem()
    api, clock = install_api()
    tokens = GitHubAppInstallationTokens("1", PemAppJwtSigner(private), api, clock=clock)
    await asyncio.gather(*(tokens.token_for(machine_principal()) for _ in range(5)))
    assert len(api.writes) == 1
    await tokens.token_for(machine_principal(toolsets=frozenset({Toolset.ISSUES})))  # different perms
    assert len(api.writes) == 2


async def test_installation_tokens_require_scope():
    private, _ = pem()
    tokens = GitHubAppInstallationTokens("1", PemAppJwtSigner(private), FakeGitHub())
    for bad in (machine_principal(installation_id=None), machine_principal(repo_allowlist=frozenset()), machine_principal(toolsets=None)):
        with pytest.raises(GitHubError):
            await tokens.token_for(bad)
