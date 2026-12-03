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


# --------------------------------------------------------- response observer
@respx.mock
async def test_observer_sees_status_and_permission_header_on_success_and_on_errors():
    seen = []
    c = HttpxGitHubClient(make_settings(github_max_retries=0), on_response=lambda *a: seen.append(a))
    respx.get(f"{API}/ok").mock(return_value=httpx.Response(200, json={}, headers={"x-accepted-github-permissions": "issues=read"}))
    respx.get(f"{API}/denied").mock(return_value=httpx.Response(403, json={"message": "no"}, headers={"x-accepted-github-permissions": "contents=write; pull_requests=write"}))
    respx.get(f"{API}/missing").mock(return_value=httpx.Response(404, json={}))
    await c.get_json("t", "/ok")
    for path in ("/denied", "/missing"):
        with pytest.raises(GitHubError):
            await c.get_json("t", path)
    assert [(m, p, s) for m, p, s, _ in seen] == [("GET", "/ok", 200), ("GET", "/denied", 403), ("GET", "/missing", 404)]
    assert seen[0][3] == {"x-accepted-github-permissions": "issues=read"}
    assert seen[1][3]["x-accepted-github-permissions"] == "contents=write; pull_requests=write"  # visible on a 403
    assert seen[2][3] == {}


@respx.mock
async def test_observer_never_receives_credentials_or_bodies():
    seen = []
    c = HttpxGitHubClient(make_settings(), on_response=lambda *a: seen.append(a))
    respx.post(f"{API}/x").mock(return_value=httpx.Response(
        201, json={"secret": "BODY-SECRET"}, headers={"set-cookie": "s=1", "authorization": "Bearer leak", "x-github-request-id": "ABC"}
    ))
    await c.send_json("TOKEN-SECRET", "POST", "/x", {"password": "REQUEST-SECRET"})
    flat = repr(seen)
    assert "TOKEN-SECRET" not in flat and "BODY-SECRET" not in flat and "REQUEST-SECRET" not in flat and "leak" not in flat
    assert seen[0][3] == {"x-github-request-id": "ABC"}  # allowlisted headers only


@respx.mock
async def test_a_failing_observer_cannot_break_a_real_call():
    def boom(*_):
        raise RuntimeError("observer bug")

    c = HttpxGitHubClient(make_settings(), on_response=boom)
    respx.get(f"{API}/ok").mock(return_value=httpx.Response(200, json={"fine": True}))
    assert await c.get_json("t", "/ok") == {"fine": True}


@respx.mock
async def test_no_observer_is_the_default_and_costs_nothing():
    c = HttpxGitHubClient(make_settings())
    respx.get(f"{API}/ok").mock(return_value=httpx.Response(200, json={}))
    assert await c.get_json("t", "/ok") == {}


# ------------------------------------------------- permission-aware error messages
from github.errors import describe_permissions  # noqa: E402


@pytest.mark.parametrize(
    "header,expected",
    [
        ("issues=read", "issues: read"),
        ("issues=write; pull_requests=write", "issues: write (or pull_requests: write)"),
        ("contents=write; contents=write,workflows=write", "contents: write"),  # the larger alternative is redundant
        ("contents=write,workflows=write", "contents: write and workflows: write"),
        ("members=read", "members: read (an organisation-level permission)"),
        ("allows_permissionless_access=true", None),
        ("", None),
        (None, None),
    ],
)
def test_describe_permissions(header, expected):
    assert describe_permissions(header) == expected


@respx.mock
async def test_403_names_the_missing_permission_when_github_says_which(client):
    respx.get(f"{API}/x").mock(return_value=httpx.Response(403, json={"message": "no"}, headers={"x-accepted-github-permissions": "contents=write"}))
    with pytest.raises(GitHubAuthError) as e:
        await client.get_json("t", "/x")
    assert "needs the App permission contents: write" in e.value.safe_message
    assert "installed" in e.value.safe_message  # still points at the other common cause
    assert e.value.accepted_permissions == "contents=write"


@respx.mock
async def test_403_without_a_header_keeps_the_generic_message(client):
    respx.get(f"{API}/x").mock(return_value=httpx.Response(403, json={"message": "no"}))
    with pytest.raises(GitHubAuthError, match="may not be installed on this repository"):
        await client.get_json("t", "/x")


@respx.mock
async def test_404_adds_the_permission_hint_only_when_known(client):
    respx.get(f"{API}/teams").mock(return_value=httpx.Response(404, json={}, headers={"x-accepted-github-permissions": "members=read"}))
    respx.get(f"{API}/plain").mock(return_value=httpx.Response(404, json={}))
    with pytest.raises(GitHubNotFound) as hint:
        await client.get_json("t", "/teams")
    assert "members: read (an organisation-level permission)" in hint.value.safe_message
    with pytest.raises(GitHubNotFound) as plain:
        await client.get_json("t", "/plain")
    assert plain.value.safe_message == "Not found, or the app has no access to it."


@respx.mock
async def test_permissionless_endpoints_never_produce_a_permission_hint(client):
    respx.get(f"{API}/search").mock(return_value=httpx.Response(403, json={}, headers={"x-accepted-github-permissions": "allows_permissionless_access=true"}))
    with pytest.raises(GitHubAuthError) as e:
        await client.get_json("t", "/search")
    assert "needs the App permission" not in e.value.safe_message


@respx.mock
async def test_422_keeps_github_detail_and_the_permission_header(client):
    respx.post(f"{API}/x").mock(return_value=httpx.Response(422, json={"message": "Reference already exists"}, headers={"x-accepted-github-permissions": "contents=write"}))
    with pytest.raises(GitHubError) as e:
        await client.send_json("t", "POST", "/x", {})
    assert "Reference already exists" in e.value.safe_message and e.value.accepted_permissions == "contents=write"


@respx.mock
async def test_403_on_a_permissionless_endpoint_says_the_token_kind_is_wrong_not_that_a_permission_is_missing(client):
    respx.get(f"{API}/user").mock(return_value=httpx.Response(403, json={}, headers={"x-accepted-github-permissions": "allows_permissionless_access=true"}))
    with pytest.raises(GitHubAuthError) as e:
        await client.get_json("t", "/user")
    assert "not available to this kind of token" in e.value.safe_message
    assert "lacks the required permission" not in e.value.safe_message and "may not be installed" not in e.value.safe_message
