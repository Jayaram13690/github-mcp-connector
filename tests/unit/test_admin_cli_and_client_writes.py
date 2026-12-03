import httpx
import pytest
import respx
from key_value.aio.stores.memory import MemoryStore

from auth.machine_clients import StoreMachineRegistry
from cli.admin import build_parser, run
from config import ConfigError, Toolset
from github import CircuitBreaker, HttpxGitHubClient
from github.errors import GitHubError, GitHubUnavailable
from tests.conftest import make_settings

API = "https://api.github.com"


# ------------------------------------------------------------------- CLI
async def cli(registry, *argv):
    return await run(build_parser().parse_args(argv), registry, "default")


async def test_cli_create_list_rotate_revoke(capsys):
    registry = StoreMachineRegistry(MemoryStore())
    assert await cli(registry, "machine-client", "create", "--owner", "team", "--installation-id", "9", "--repo", "Org/Api") == 0
    out = capsys.readouterr().out
    client_id = next(line.split()[1] for line in out.splitlines() if line.startswith("client_id"))
    secret = next(line.split()[1] for line in out.splitlines() if line.startswith("secret"))
    assert await registry.authenticate(client_id, secret)
    assert "issues_write" not in out  # read-only by default

    await cli(registry, "machine-client", "list")
    listing = capsys.readouterr().out
    assert client_id in listing and secret not in listing  # secrets never listed

    await cli(registry, "service-key", "create", "--client-id", client_id)
    key = capsys.readouterr().out.split("service key:")[1].split()[0]
    assert await registry.authenticate_service_key(key)

    assert await cli(registry, "machine-client", "rotate", client_id) == 0
    assert await registry.authenticate(client_id, secret) is None
    assert await cli(registry, "machine-client", "revoke", client_id) == 0
    assert await cli(registry, "machine-client", "revoke", client_id) == 1  # already gone
    assert await registry.authenticate_service_key(key) is None


def test_cli_refuses_destructive_toolsets_for_machines():
    with pytest.raises(SystemExit):
        build_parser().parse_args(
            ["machine-client", "create", "--owner", "t", "--installation-id", "1", "--repo", "o/r", "--toolset", "repos_destructive"]
        )


def test_cli_accepts_write_toolset_explicitly():
    args = build_parser().parse_args(
        ["machine-client", "create", "--owner", "t", "--installation-id", "1", "--repo", "o/r", "--toolset", "issues_write"]
    )
    assert args.toolset == [Toolset.ISSUES_WRITE]


async def test_cli_enforces_90_day_cap():
    registry = StoreMachineRegistry(MemoryStore())
    with pytest.raises(ValueError):
        await cli(registry, "machine-client", "create", "--owner", "t", "--installation-id", "1", "--repo", "o/r", "--days", "400")


# --------------------------------------------------------- client: writes
@pytest.fixture
def client():
    return HttpxGitHubClient(make_settings(github_max_retries=2), breaker=CircuitBreaker(threshold=50))


@respx.mock
async def test_writes_are_never_retried(client, monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr("asyncio.sleep", no_sleep)
    route = respx.post(f"{API}/repos/o/r/issues").mock(return_value=httpx.Response(503))
    with pytest.raises(GitHubUnavailable):
        await client.send_json("t", "POST", "/repos/o/r/issues", {"title": "x"})
    assert route.call_count == 1  # a retry could create a duplicate issue


@respx.mock
async def test_write_rate_limit_is_not_retried(client):
    route = respx.post(f"{API}/x").mock(return_value=httpx.Response(429, headers={"retry-after": "1"}))
    with pytest.raises(GitHubError):
        await client.send_json("t", "POST", "/x", {})
    assert route.call_count == 1


@respx.mock
async def test_send_json_body_headers_and_204(client):
    route = respx.delete(f"{API}/repos/o/r/contents/a").mock(return_value=httpx.Response(204))
    assert await client.send_json("tok", "DELETE", "/repos/o/r/contents/a", {"sha": "s"}) == {}
    req = route.calls[0].request
    assert req.headers["authorization"] == "Bearer tok" and b'"sha"' in req.content


@respx.mock
async def test_422_surfaces_redacted_github_message(client):
    respx.post(f"{API}/x").mock(
        return_value=httpx.Response(422, json={"message": "Reference already exists ghp_" + "a" * 36})
    )
    with pytest.raises(GitHubError) as e:
        await client.send_json("t", "POST", "/x", {})
    assert "Reference already exists" in e.value.safe_message
    assert "ghp_" not in e.value.safe_message


async def test_unsupported_method_rejected(client):
    with pytest.raises(GitHubError):
        await client.send_json("t", "GET", "/x")


# ----------------------------------------------------------- settings
def test_machine_auth_requires_app_credentials_and_store():
    with pytest.raises(ConfigError, match="GITHUB_APP_ID"):
        make_settings(enable_machine_auth=True)
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    ).decode()
    with pytest.raises(ConfigError, match="REDIS_URL"):
        make_settings(enable_machine_auth=True, github_app_id="1", github_app_private_key=pem)
    ok = make_settings(enable_machine_auth=True, github_app_id="1", github_app_private_key=pem, machine_store_dir="d")
    assert ok.enable_machine_auth


def test_private_key_validated_and_single_line_env_form_accepted():
    with pytest.raises(ConfigError, match="PEM"):
        make_settings(github_app_private_key="not a key")
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    ).decode()
    one_line = pem.strip().replace("\n", "\\n")  # how it appears in a .env file
    s = make_settings(github_app_private_key=one_line)
    assert "BEGIN PRIVATE KEY" in s.github_app_private_key.get_secret_value()
    assert "PRIVATE KEY" not in repr(s)


def test_empty_optional_values_are_none():
    s = make_settings(github_app_private_key="", github_app_id="", machine_store_dir="")
    assert s.github_app_private_key is None and s.github_app_id is None


def test_write_flags_default_off():
    s = make_settings()
    assert not any(t.value.endswith(("_write", "_destructive")) for t in s.enabled_toolsets)
