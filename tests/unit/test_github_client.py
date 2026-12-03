import httpx
import pytest
import respx

from github import CircuitBreaker, HttpxGitHubClient
from github.errors import GitHubAuthError, GitHubError, GitHubNotFound, GitHubRateLimited, GitHubUnavailable
from tests.conftest import make_settings

API = "https://api.github.com"


@pytest.fixture
def client():
    return HttpxGitHubClient(make_settings(github_max_retries=2), breaker=CircuitBreaker(threshold=3, cooldown=60))


@pytest.fixture
def no_sleep(monkeypatch):
    slept: list[float] = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr("asyncio.sleep", fake_sleep)
    return slept


@respx.mock
async def test_sends_required_headers_and_token(client):
    route = respx.get(f"{API}/user").mock(return_value=httpx.Response(200, json={"login": "o"}))
    assert await client.get_json("tok123", "/user") == {"login": "o"}
    sent = route.calls[0].request.headers
    assert sent["authorization"] == "Bearer tok123"
    assert sent["x-github-api-version"] == "2022-11-28"


@respx.mock
@pytest.mark.parametrize("status,exc", [(401, GitHubAuthError), (403, GitHubAuthError), (404, GitHubNotFound)])
async def test_error_mapping_is_safe(client, status, exc):
    respx.get(f"{API}/x").mock(return_value=httpx.Response(status, json={"message": "secret-detail"}))
    with pytest.raises(exc) as e:
        await client.get_json("t", "/x")
    assert "secret-detail" not in e.value.safe_message


@respx.mock
async def test_4xx_not_retried(client):
    route = respx.get(f"{API}/x").mock(return_value=httpx.Response(404))
    with pytest.raises(GitHubNotFound):
        await client.get_json("t", "/x")
    assert route.call_count == 1


@respx.mock
async def test_retries_5xx_then_succeeds(client, no_sleep):
    route = respx.get(f"{API}/x").mock(side_effect=[httpx.Response(502), httpx.Response(200, json={"ok": 1})])
    assert await client.get_json("t", "/x") == {"ok": 1}
    assert route.call_count == 2


@respx.mock
async def test_gives_up_after_bounded_retries(client, no_sleep):
    route = respx.get(f"{API}/x").mock(return_value=httpx.Response(503))
    with pytest.raises(GitHubUnavailable):
        await client.get_json("t", "/x")
    assert route.call_count == 3  # 1 + 2 retries


@respx.mock
async def test_rate_limit_honors_retry_after(client, no_sleep):
    respx.get(f"{API}/x").mock(
        side_effect=[httpx.Response(429, headers={"retry-after": "2"}), httpx.Response(200, json={})]
    )
    await client.get_json("t", "/x")
    assert no_sleep == [2.0]


@respx.mock
async def test_rate_limit_with_huge_retry_after_fails_fast(client):
    respx.get(f"{API}/x").mock(return_value=httpx.Response(429, headers={"retry-after": "3600"}))
    with pytest.raises(GitHubRateLimited):
        await client.get_json("t", "/x")


@respx.mock
async def test_circuit_breaker_opens(client, no_sleep):
    route = respx.get(f"{API}/x").mock(return_value=httpx.Response(500))
    with pytest.raises(GitHubUnavailable):
        await client.get_json("t", "/x")
    calls = route.call_count
    with pytest.raises(GitHubUnavailable, match="circuit"):
        await client.get_json("t", "/x")
    assert route.call_count == calls  # no upstream call while open


@respx.mock
async def test_logs_redirect_drops_credentials(client):
    respx.get(f"{API}/jobs/1/logs").mock(
        return_value=httpx.Response(302, headers={"location": "https://pipelines.actions.githubusercontent.com/log"})
    )
    blob = respx.get("https://pipelines.actions.githubusercontent.com/log").mock(
        return_value=httpx.Response(200, text="line1\nline2")
    )
    assert await client.get_text("tok", "/jobs/1/logs") == "line1\nline2"
    assert "authorization" not in blob.calls[0].request.headers


@respx.mock
async def test_logs_redirect_to_unknown_host_rejected(client):
    respx.get(f"{API}/jobs/2/logs").mock(
        return_value=httpx.Response(302, headers={"location": "https://evil.example.com/steal"})
    )
    with pytest.raises(GitHubError, match="unexpected host"):
        await client.get_text("tok", "/jobs/2/logs")


async def test_rejects_non_rooted_path(client):
    with pytest.raises(GitHubError):
        await client.get_json("t", "https://evil.com/x")
