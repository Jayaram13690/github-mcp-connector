"""Resolve the verified caller and the GitHub token to use for the current request."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from fastmcp.server.auth import AccessToken
from fastmcp.server.dependencies import get_access_token

from auth.installation_tokens import InstallationTokens
from auth.machine_tokens import MACHINE, PRINCIPAL_CLAIM
from config.toolsets import Toolset
from policy import Principal, PrincipalType


class AuthenticationError(RuntimeError):
    """No verified caller on this request."""


@dataclass(frozen=True, slots=True)
class CallerContext:
    principal: Principal
    github_token: str = field(default="", repr=False)  # never leak the token


class TokenSource(Protocol):
    def principal(self) -> Principal:
        """Cheap, no network: who is calling (used for tool visibility)."""
        ...

    async def current(self) -> CallerContext:
        """Principal plus the GitHub token to use for upstream calls."""
        ...


def principal_from_access_token(access: AccessToken, tenant_id: str) -> Principal:
    claims = access.claims or {}
    if claims.get(PRINCIPAL_CLAIM) == MACHINE:
        return Principal(
            PrincipalType.MACHINE,
            str(claims["tenant_id"]),
            str(claims["sub"]),
            toolsets=frozenset(Toolset(t) for t in claims["toolsets"]),
            repo_allowlist=frozenset(str(r).lower() for r in claims["repos"]),
            installation_id=int(claims["installation_id"]),
        )
    subject = str(claims.get("sub") or claims.get("login") or "unknown")
    login = claims.get("login")
    return Principal(PrincipalType.USER, tenant_id, subject, login=str(login) if login else None)


class FastMCPTokenSource:
    """Machine principals get a minted installation token; users get their own GitHub token.

    The GitHub token a user's tool call receives is the upstream token the OAuth proxy
    swapped in. MCP bearer tokens are never forwarded to GitHub.
    """

    def __init__(self, tenant_id: str, installation_tokens: InstallationTokens | None = None) -> None:
        self._tenant_id = tenant_id
        self._installations = installation_tokens

    def _access(self) -> AccessToken:
        access = get_access_token()
        if access is None or not access.token:
            raise AuthenticationError("authentication required")
        return access

    def principal(self) -> Principal:
        return principal_from_access_token(self._access(), self._tenant_id)

    async def current(self) -> CallerContext:
        access = self._access()
        principal = principal_from_access_token(access, self._tenant_id)
        if principal.type is PrincipalType.MACHINE:
            if self._installations is None:
                raise AuthenticationError("machine authentication is not configured")
            return CallerContext(principal, await self._installations.token_for(principal))
        return CallerContext(principal, access.token)
