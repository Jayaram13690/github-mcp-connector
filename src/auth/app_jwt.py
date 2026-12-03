"""Signing of GitHub App JWTs behind an interface.

``PemAppJwtSigner`` holds the private key in process memory (fine for local development and
for keys mounted from a secrets manager). A KMS / Key Vault implementation can replace it
later without touching the code that mints installation tokens: the key never has to enter
this process, which only needs ``sign(claims)``.
"""

from __future__ import annotations

from typing import Any, Protocol

import jwt

from config.secrets import parse_rsa_private_key


class AppJwtSigner(Protocol):
    def sign(self, claims: dict[str, Any]) -> str:
        """Return a compact RS256 JWT for ``claims``."""
        ...


class PemAppJwtSigner:
    def __init__(self, pem: str) -> None:
        # Parse once and keep the key object, not the PEM text, so the text cannot be
        # reached by accident (repr, logging, serialization).
        self._key = parse_rsa_private_key(pem)

    def sign(self, claims: dict[str, Any]) -> str:
        return jwt.encode(claims, self._key, algorithm="RS256")

    def __repr__(self) -> str:
        return "PemAppJwtSigner(<redacted>)"
