"""Outbound GitHub REST client: fixed host, bounded GET-only retries, circuit breaker."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

from config import Settings
from github.errors import (
    GitHubError,
    GitHubRateLimited,
    GitHubUnavailable,
    ResponseTooLarge,
    from_status,
)

log = logging.getLogger("github_mcp.github")

_MAX_RETRY_AFTER = 5.0
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_LOG_REDIRECT_SUFFIXES = (".githubusercontent.com", ".blob.core.windows.net")


# Headers an observer may see. x-accepted-github-permissions names the permission an endpoint requires.
OBSERVED_HEADERS = ("x-accepted-github-permissions", "x-ratelimit-remaining", "x-ratelimit-resource", "x-github-request-id")
ResponseObserver = Callable[[str, str, int, Mapping[str, str]], None]


class GitHubApi(Protocol):
    async def get_json(self, token: str, path: str, params: dict[str, Any] | None = None) -> Any: ...

    async def get_text(self, token: str, path: str, params: dict[str, Any] | None = None) -> str: ...

    async def send_json(
        self, token: str, method: str, path: str, body: dict[str, Any] | None = None
    ) -> Any:
        """POST/PUT/PATCH/DELETE. Never retried automatically (a retry could duplicate a write)."""
        ...


class CircuitBreaker:
    """Opens after N consecutive upstream failures; half-opens after a cool-down."""

    def __init__(self, threshold: int = 5, cooldown: float = 30.0) -> None:
        self._threshold = threshold
        self._cooldown = cooldown
        self._failures = 0
        self._opened_at: float | None = None

    def allow(self) -> bool:
        if self._opened_at is None:
            return True
        if time.monotonic() - self._opened_at >= self._cooldown:
            return True  # half-open: let one attempt through
        return False

    def success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def failure(self) -> None:
        self._failures += 1
        if self._failures >= self._threshold:
            self._opened_at = time.monotonic()


class HttpxGitHubClient:
    """Implements GitHubApi. The token is supplied per call and never stored."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        breaker: CircuitBreaker | None = None,
        on_response: ResponseObserver | None = None,
    ) -> None:
        self._on_response = on_response
        self._max_chars = settings.max_response_chars
        self._retries = settings.github_max_retries
        self._breaker = breaker or CircuitBreaker()
        self._base_host = urlparse(settings.github_api_base_url).hostname
        self._client = httpx.AsyncClient(
            base_url=settings.github_api_base_url,
            timeout=settings.github_timeout_seconds,
            follow_redirects=False,  # a redirect must never carry the token to another host
            transport=transport,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": settings.github_api_version,
                "User-Agent": "github-mcp-connector",
            },
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _observe(self, method: str, path: str, response: httpx.Response) -> None:
        """Tell the optional observer about a response. It gets method, path, status and a small allowlist of
        headers: never the token, the request body or the response body. Observer errors are swallowed."""
        if self._on_response is None:
            return
        headers = {k: response.headers[k] for k in OBSERVED_HEADERS if k in response.headers}
        try:
            self._on_response(method, path, response.status_code, headers)
        except Exception:  # noqa: BLE001 - observability must never break a real call
            log.debug("response observer failed", exc_info=True)

    # -- public API -------------------------------------------------------
    async def get_json(self, token: str, path: str, params: dict[str, Any] | None = None) -> Any:
        response = await self._request(token, path, params)
        if len(response.content) > self._max_chars * 4:
            raise ResponseTooLarge("GitHub response is too large; narrow the request.")
        try:
            return response.json()
        except ValueError as exc:
            raise GitHubError("GitHub returned an unreadable response.") from exc

    async def get_text(self, token: str, path: str, params: dict[str, Any] | None = None) -> str:
        """GET text; follows at most one redirect to an allowlisted host WITHOUT credentials."""
        response = await self._request(token, path, params, allow_redirect=True)
        if response.is_redirect:
            location = response.headers.get("location", "")
            parsed = urlparse(location)
            host = parsed.hostname or ""
            if parsed.scheme != "https" or not host.endswith(_LOG_REDIRECT_SUFFIXES):
                raise GitHubError("GitHub redirected to an unexpected host.")
            async with httpx.AsyncClient(timeout=self._client.timeout, follow_redirects=False) as bare:
                response = await bare.get(location)  # no Authorization header
            if response.status_code != 200:
                raise from_status(response.status_code, response.headers.get("x-accepted-github-permissions"))
        return response.text[: self._max_chars * 4]

    async def send_json(
        self, token: str, method: str, path: str, body: dict[str, Any] | None = None
    ) -> Any:
        method = method.upper()
        if method not in _WRITE_METHODS:
            raise GitHubError("Unsupported method.")
        response = await self._request(token, path, None, method=method, body=body)
        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise GitHubError("GitHub returned an unreadable response.") from exc

    # -- internals --------------------------------------------------------
    async def _request(
        self,
        token: str,
        path: str,
        params: dict[str, Any] | None,
        allow_redirect: bool = False,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        if not path.startswith("/"):
            raise GitHubError("Invalid request path.")
        if not self._breaker.allow():
            raise GitHubUnavailable("GitHub is temporarily unavailable (circuit open).")
        headers = {"Authorization": f"Bearer {token}"}
        last: GitHubError | None = None
        retries = self._retries if method == "GET" else 0  # writes are never retried
        for attempt in range(retries + 1):
            try:
                response = await self._client.request(
                    method, path, params=params, headers=headers, json=body
                )
            except httpx.HTTPError:
                last = GitHubUnavailable("Could not reach GitHub.")
                self._breaker.failure()
            else:
                status = response.status_code
                self._observe(method, path, response)
                if response.is_redirect and allow_redirect:
                    self._breaker.success()
                    return response
                if status < 400:
                    self._breaker.success()
                    return response
                if status >= 500:
                    self._breaker.failure()
                if status == 429 or (status == 403 and response.headers.get("x-ratelimit-remaining") == "0"):
                    last = GitHubRateLimited("GitHub rate limit reached. Retry later.", status)
                    delay = _retry_delay(response)
                    if delay is None or attempt >= retries:
                        raise last
                    await asyncio.sleep(delay)
                    continue
                last = _with_detail(from_status(status, response.headers.get("x-accepted-github-permissions")), response)
                if status < 500:
                    raise last
            if attempt < retries:
                await asyncio.sleep(min(0.2 * 2**attempt, 1.0))
        assert last is not None
        log.warning("github request failed", extra={"status": last.status})
        raise last


def _retry_delay(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        delay = float(value)
    except ValueError:
        return None
    return delay if 0 <= delay <= _MAX_RETRY_AFTER else None


def _with_detail(error: GitHubError, response: httpx.Response) -> GitHubError:
    """Append GitHub's short validation message for 405/409/422 so write failures are actionable."""
    if response.status_code not in (405, 409, 422):
        return error
    try:
        message = str(response.json().get("message", ""))[:200]
    except (ValueError, AttributeError):
        return error
    if not message:
        return error
    from observability.logging import redact

    return type(error)(f"{error.safe_message} GitHub says: {redact(message)}", error.status, error.accepted_permissions)
