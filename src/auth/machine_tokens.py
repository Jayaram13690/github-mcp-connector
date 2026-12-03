"""Machine JWTs and the verifiers MultiAuth uses for machine principals.

Machine JWTs are signed with a key derived from JWT_SIGNING_KEY under a
distinct label, so a user token can never verify as a machine token (and vice
versa). Authorization data (toolsets, repos, installation) is NOT trusted from
the token: it is re-read from the registry on every request, so revoking or
editing a client takes effect immediately.
"""

from __future__ import annotations

import secrets
import time
from typing import Any

import jwt
from fastmcp.server.auth import AccessToken, TokenVerifier

from auth.machine_clients import MachineClient, MachineRegistry
from config.secrets import derive_key as _hkdf_derive

PRINCIPAL_CLAIM = "ghmcp_principal"  # set only by the verifiers in this module
MACHINE = "machine"


def derive_key(signing_key: str, label: str) -> bytes:
    """HKDF subkey: a user-token key and a machine-token key can never be the same value."""
    return _hkdf_derive(signing_key, label)


def machine_claims(client: MachineClient) -> dict[str, Any]:
    return {
        PRINCIPAL_CLAIM: MACHINE,
        "sub": f"client:{client.client_id}",
        "client_id": client.client_id,
        "tenant_id": client.tenant_id,
        "installation_id": client.installation_id,
        "toolsets": [t.value for t in client.toolsets],
        "repos": list(client.repo_allowlist),
    }


class MachineTokenIssuer:
    def __init__(self, signing_key: str, issuer: str, audience: str, ttl_seconds: int) -> None:
        self._key = derive_key(signing_key, "machine-jwt")
        self._issuer = issuer
        self._audience = audience
        self.ttl = ttl_seconds

    def issue(self, client: MachineClient) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": self._issuer,
                "aud": self._audience,
                "sub": f"client:{client.client_id}",
                "typ": MACHINE,
                "iat": now,
                "exp": now + self.ttl,
                "jti": secrets.token_hex(12),
            },
            self._key,
            algorithm="HS256",
        )

    def decode(self, token: str) -> dict[str, Any] | None:
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=["HS256"],  # never trust the token's alg header
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iat", "aud", "iss", "sub", "jti"]},
            )
        except jwt.PyJWTError:
            return None
        return claims if claims.get("typ") == MACHINE else None


class MachineJWTVerifier(TokenVerifier):
    def __init__(self, issuer: MachineTokenIssuer, registry: MachineRegistry) -> None:
        super().__init__()
        self._issuer = issuer
        self._registry = registry

    async def verify_token(self, token: str) -> AccessToken | None:
        claims = self._issuer.decode(token)
        if claims is None:
            return None
        client_id = str(claims["sub"]).removeprefix("client:")
        client = await self._registry.get(client_id)
        if client is None or not client.active():
            return None
        return AccessToken(
            token=token,
            client_id=client.client_id,
            scopes=[],
            expires_at=int(claims["exp"]),
            subject=claims["sub"],
            claims=machine_claims(client),
        )


class ServiceKeyVerifier(TokenVerifier):
    """Opaque service keys for hosts that can only send a static bearer (e.g. Foundry connections)."""

    def __init__(self, registry: MachineRegistry) -> None:
        super().__init__()
        self._registry = registry

    async def verify_token(self, token: str) -> AccessToken | None:
        client = await self._registry.authenticate_service_key(token)
        if client is None:
            return None
        return AccessToken(
            token=token,
            client_id=client.client_id,
            scopes=[],
            expires_at=None,
            subject=f"client:{client.client_id}",
            claims=machine_claims(client),
        )
