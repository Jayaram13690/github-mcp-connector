"""POST /oauth/machine-token: OAuth 2.0 client_credentials for unattended agents."""

from __future__ import annotations

import base64
import binascii
import logging
import re
import time
from collections import deque

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from auth.machine_clients import MachineRegistry
from auth.machine_tokens import MachineTokenIssuer

log = logging.getLogger("github_mcp.auth")

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_CLIENT_ID = re.compile(r"^mc_[0-9a-f]{16}$")
_MAX_FAILURES = 10
_MAX_TRACKED = 10_000
_WINDOW = 300.0


class FailureThrottle:
    """Per-key failed-attempt limiter (in-process; put a WAF/gateway limit in front for replicas)."""

    def __init__(self, max_failures: int = _MAX_FAILURES, window: float = _WINDOW) -> None:
        self._max = max_failures
        self._window = window
        self._failures: dict[str, deque[float]] = {}

    def blocked(self, key: str) -> bool:
        q = self._failures.get(key)
        if not q:
            return False
        cutoff = time.monotonic() - self._window
        while q and q[0] < cutoff:
            q.popleft()
        if not q:
            del self._failures[key]
        return len(q) >= self._max

    def record(self, key: str) -> None:
        if key not in self._failures and len(self._failures) >= _MAX_TRACKED:
            self._prune()
        self._failures.setdefault(key, deque()).append(time.monotonic())

    def _prune(self) -> None:
        cutoff = time.monotonic() - self._window
        for key in [k for k, q in self._failures.items() if not q or q[-1] < cutoff]:
            del self._failures[key]
        if len(self._failures) >= _MAX_TRACKED:  # still full: drop the oldest half
            for key in list(self._failures)[: _MAX_TRACKED // 2]:
                del self._failures[key]


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status, headers=_NO_STORE)


def _credentials(request: Request, form: dict[str, str]) -> tuple[str, str]:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            user, _, secret = base64.b64decode(header[6:]).decode().partition(":")
            return user, secret
        except (binascii.Error, UnicodeDecodeError):
            return "", ""
    return form.get("client_id", ""), form.get("client_secret", "")


def register_machine_token_route(
    mcp: FastMCP,
    registry: MachineRegistry,
    issuer: MachineTokenIssuer,
    throttle: FailureThrottle | None = None,
) -> None:
    limiter = throttle or FailureThrottle()

    @mcp.custom_route("/oauth/machine-token", methods=["POST"])
    async def machine_token(request: Request) -> JSONResponse:
        if len(await request.body()) > 4096:
            return _error(413, "invalid_request")
        form = {k: str(v) for k, v in (await request.form()).items()}
        if form.get("grant_type") != "client_credentials":
            return _error(400, "unsupported_grant_type")

        client_id, secret = _credentials(request, form)
        ip = request.client.host if request.client else "unknown"
        if limiter.blocked(f"id:{client_id[:64]}") or limiter.blocked(f"ip:{ip}"):
            log.warning("machine token throttled", extra={"event": "machine_token_throttled", "ip": ip})
            return _error(429, "slow_down")

        client = (
            await registry.authenticate(client_id, secret)
            if _CLIENT_ID.match(client_id) and secret
            else None
        )
        if client is None:
            limiter.record(f"id:{client_id[:64]}")
            limiter.record(f"ip:{ip}")
            log.warning("machine token denied", extra={"event": "machine_token_denied", "client_id": client_id[:64]})
            return _error(401, "invalid_client")  # same answer for unknown, wrong secret, expired, disabled

        log.info(
            "machine token issued",
            extra={"event": "machine_token_issued", "client_id": client.client_id, "tenant": client.tenant_id},
        )
        return JSONResponse(
            {"access_token": issuer.issue(client), "token_type": "Bearer", "expires_in": issuer.ttl},
            headers=_NO_STORE,
        )
