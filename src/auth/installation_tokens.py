"""GitHub App installation tokens for machine principals.

Signs a short-lived App JWT (RS256), exchanges it for an installation token
limited to the client's allowlisted repositories and minimum permissions, and
caches it in memory (never persisted) until shortly before expiry.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Protocol

import jwt

from auth.permissions import permissions_for
from github import GitHubApi
from github.errors import GitHubError
from policy import Principal

_REFRESH_BUFFER = 300.0  # refresh 5 minutes before expiry


class InstallationTokens(Protocol):
    async def token_for(self, principal: Principal) -> str: ...


class GitHubAppInstallationTokens:
    def __init__(self, app_id: str, private_key_pem: str, api: GitHubApi, clock=time.time) -> None:
        self._app_id = app_id
        self._key = private_key_pem
        self._api = api
        self._clock = clock
        self._cache: dict[tuple, tuple[str, float]] = {}
        self._locks: dict[tuple, asyncio.Lock] = {}

    def _app_jwt(self) -> str:
        now = int(self._clock())
        # GitHub: iat in the past for clock drift, exp at most 10 minutes ahead.
        return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": self._app_id}, self._key, algorithm="RS256")

    async def token_for(self, principal: Principal) -> str:
        if principal.installation_id is None or not principal.repo_allowlist or principal.toolsets is None:
            raise GitHubError("Machine principal is missing its installation or repository scope.")
        repos = tuple(sorted(r.split("/", 1)[1] for r in principal.repo_allowlist))
        permissions = permissions_for(principal.toolsets)
        key = (principal.installation_id, repos, tuple(sorted(permissions.items())))

        cached = self._cache.get(key)
        if cached and cached[1] - self._clock() > _REFRESH_BUFFER:
            return cached[0]
        async with self._locks.setdefault(key, asyncio.Lock()):  # single-flight per scope
            cached = self._cache.get(key)
            if cached and cached[1] - self._clock() > _REFRESH_BUFFER:
                return cached[0]
            data = await self._api.send_json(
                self._app_jwt(),
                "POST",
                f"/app/installations/{principal.installation_id}/access_tokens",
                {"repositories": list(repos), "permissions": permissions},
            )
            token = data.get("token")
            if not token:
                raise GitHubError("GitHub did not return an installation token.")
            expires = datetime.fromisoformat(str(data["expires_at"]).replace("Z", "+00:00")).timestamp()
            self._cache[key] = (token, expires)
            return token
