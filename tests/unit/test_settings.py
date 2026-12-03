import pytest

from config import ConfigError, Toolset
from tests.conftest import make_settings


def test_weak_secret_fails_closed_without_leaking():
    with pytest.raises(ConfigError) as exc:
        make_settings(jwt_signing_key="short-but-secret")
    assert "at least 32" in str(exc.value)
    assert "short-but-secret" not in str(exc.value)


def test_invalid_fernet_key_rejected():
    with pytest.raises(ConfigError):
        make_settings(storage_fernet_key="not-a-fernet-key")


def test_missing_required_values_rejected():
    from config import load_settings

    with pytest.raises(ConfigError):
        load_settings(_env_file=None)


def test_production_requires_https_and_redis():
    with pytest.raises(ConfigError, match="https"):
        make_settings(environment="production", redis_url="redis://x")
    with pytest.raises(ConfigError, match="REDIS_URL"):
        make_settings(environment="production", public_base_url="https://mcp.example.com")
    ok = make_settings(environment="production", public_base_url="https://mcp.example.com", redis_url="rediss://x")
    assert ok.resource_url == "https://mcp.example.com/mcp"


def test_base_url_must_be_origin_only():
    with pytest.raises(ConfigError):
        make_settings(public_base_url="https://mcp.example.com/some/path")


def test_trailing_slash_is_normalized():
    assert make_settings(public_base_url="https://a.example.com/").public_base_url == "https://a.example.com"


def test_toolset_flags():
    s = make_settings(enable_actions=False)
    assert Toolset.ACTIONS not in s.enabled_toolsets
    assert Toolset.REPOS in s.enabled_toolsets


def test_preregistered_client_redirects_validated():
    with pytest.raises(ConfigError):
        make_settings(mcp_oauth_clients=[{"client_id": "x", "redirect_uris": ["https://evil.com/cb#frag"]}])
    with pytest.raises(ConfigError):
        make_settings(mcp_oauth_clients=[{"client_id": "x", "redirect_uris": ["http://evil.com/cb"]}])


def test_secrets_not_in_repr():
    assert "client-secret" not in repr(make_settings())


def test_empty_redis_url_means_none_so_production_guard_still_applies():
    assert make_settings(redis_url="").redis_url is None
    with pytest.raises(ConfigError, match="REDIS_URL"):
        make_settings(environment="production", public_base_url="https://m.example.com", redis_url="")


@pytest.mark.parametrize("field", ["github_app_client_id", "github_app_client_secret", "jwt_signing_key"])
def test_env_example_placeholders_rejected(field):
    with pytest.raises(ConfigError, match="placeholder"):
        make_settings(**{field: "replace-with-random-string-of-32+-chars-xxxx"})
    with pytest.raises(ConfigError, match="placeholder"):
        make_settings(**{field: "your-value-goes-here-and-is-long-enough-1234"})


@pytest.mark.parametrize("field", ["github_app_client_id", "github_app_client_secret", "jwt_signing_key"])
def test_blank_credentials_rejected(field):
    with pytest.raises(ConfigError):
        make_settings(**{field: "   "})


def test_placeholder_public_url_rejected():
    with pytest.raises(ConfigError, match="placeholder"):
        make_settings(public_base_url="https://REPLACE-with-your-tunnel-url")
