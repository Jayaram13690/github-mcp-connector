"""Machine client and service-key registry (secrets are stored as hashes only)."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from typing import Protocol

from key_value.aio.protocols.key_value import AsyncKeyValue
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from config.toolsets import READ_TOOLSETS, Toolset

MAX_LIFETIME_DAYS = 90
SERVICE_KEY_PREFIX = "ghmcp_sk_"
_DAY = 86_400
_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_CLIENTS = "machine_clients"
_KEYS = "service_keys"
_INDEX = "__index__"


def hash_secret(secret: str) -> str:
    """SHA-256 is appropriate here: secrets are 256-bit random, not human passwords."""
    return hashlib.sha256(secret.encode()).hexdigest()


def _short(exc: ValidationError) -> str:
    """One readable line instead of pydantic's multi-line report."""
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


class MachineClient(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str
    secret_hash: str
    owner: str = Field(min_length=1, max_length=200)
    tenant_id: str
    installation_id: int = Field(ge=1)
    toolsets: list[Toolset]
    repo_allowlist: list[str] = Field(min_length=1)
    created_at: float
    expires_at: float
    rotate_by: float
    disabled: bool = False

    @field_validator("repo_allowlist")
    @classmethod
    def _repos(cls, repos: list[str]) -> list[str]:
        if any(not _REPO.match(r) for r in repos):
            raise ValueError("repo_allowlist entries must look like owner/repo")
        owners = {r.split("/")[0].lower() for r in repos}
        if len(owners) != 1:
            raise ValueError("a machine client maps to one installation: all repos must share an owner")
        return [r.lower() for r in repos]

    def active(self, now: float | None = None) -> bool:
        return not self.disabled and (now or time.time()) < self.expires_at


class ServiceKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_id: str
    secret_hash: str
    client_id: str
    created_at: float
    expires_at: float


class MachineRegistry(Protocol):
    async def get(self, client_id: str) -> MachineClient | None: ...
    async def authenticate(self, client_id: str, secret: str) -> MachineClient | None: ...
    async def authenticate_service_key(self, raw_key: str) -> MachineClient | None: ...


class StoreMachineRegistry:
    """Registry on an AsyncKeyValue store (Redis in production, file store in development).

    Deleting a client revokes it, and its service keys, immediately: every verification
    re-reads the record.
    """

    def __init__(self, store: AsyncKeyValue) -> None:
        self._store = store

    # -- clients ---------------------------------------------------------
    async def create_client(
        self,
        *,
        owner: str,
        tenant_id: str,
        installation_id: int,
        toolsets: list[Toolset] | None,
        repo_allowlist: list[str],
        days: int = MAX_LIFETIME_DAYS,
        rotate_days: int = 60,
    ) -> tuple[MachineClient, str]:
        if not 1 <= days <= MAX_LIFETIME_DAYS:
            raise ValueError(f"lifetime must be 1..{MAX_LIFETIME_DAYS} days")
        now = time.time()
        secret = secrets.token_urlsafe(32)
        try:
            client = MachineClient(
                client_id="mc_" + secrets.token_hex(8),
                secret_hash=hash_secret(secret),
                owner=owner,
                tenant_id=tenant_id,
                installation_id=installation_id,
                toolsets=sorted(toolsets or READ_TOOLSETS),  # read-only by default
                repo_allowlist=repo_allowlist,
                created_at=now,
                expires_at=now + days * _DAY,
                rotate_by=now + min(rotate_days, days) * _DAY,
            )
        except ValidationError as exc:
            raise ValueError(_short(exc)) from None
        await self._save(client)
        await self._index_add(client.client_id)
        return client, secret

    async def rotate_secret(self, client_id: str) -> str | None:
        client = await self.get(client_id)
        if client is None:
            return None
        secret = secrets.token_urlsafe(32)
        now = time.time()
        await self._save(client.model_copy(update={"secret_hash": hash_secret(secret), "rotate_by": now + 60 * _DAY}))
        return secret

    async def update_client(
        self,
        client_id: str,
        *,
        repo_allowlist: list[str] | None = None,
        toolsets: list[Toolset] | None = None,
        disabled: bool | None = None,
    ) -> tuple[MachineClient, MachineClient] | None:
        """Change a client in place. Returns (before, after), or None if the client is unknown.

        The secret, expiry and service keys are untouched. The result is re-validated, so the same
        rules apply as at creation (non-empty allowlist, one owner). Because every request re-reads
        the registry, the change applies to tokens that were already issued.
        """
        before = await self.get(client_id)
        if before is None:
            return None
        changes: dict[str, object] = {}
        if repo_allowlist is not None:
            changes["repo_allowlist"] = repo_allowlist
        if toolsets is not None:
            changes["toolsets"] = sorted(toolsets)
        if disabled is not None:
            changes["disabled"] = disabled
        try:
            after = MachineClient.model_validate({**before.model_dump(mode="json"), **changes})
        except ValidationError as exc:
            raise ValueError(_short(exc)) from None
        await self._save(after)
        return before, after

    async def revoke_client(self, client_id: str) -> bool:
        removed = await self._store.delete(client_id, collection=_CLIENTS)
        await self._index_remove(client_id)
        return removed

    async def get(self, client_id: str) -> MachineClient | None:
        raw = await self._store.get(client_id, collection=_CLIENTS)
        return MachineClient.model_validate(raw) if raw else None

    async def list_clients(self) -> list[MachineClient]:
        ids = (await self._store.get(_INDEX, collection=_CLIENTS) or {}).get("ids", [])
        found = [await self.get(i) for i in ids]
        return [c for c in found if c is not None]

    async def authenticate(self, client_id: str, secret: str) -> MachineClient | None:
        client = await self.get(client_id)
        candidate = hash_secret(secret)
        expected = client.secret_hash if client else hash_secret("dummy")  # constant-ish time
        ok = hmac.compare_digest(candidate, expected)
        return client if client and ok and client.active() else None

    # -- service keys ----------------------------------------------------
    async def create_service_key(self, client_id: str, days: int = MAX_LIFETIME_DAYS) -> str:
        if not 1 <= days <= MAX_LIFETIME_DAYS:
            raise ValueError(f"lifetime must be 1..{MAX_LIFETIME_DAYS} days")
        client = await self.get(client_id)
        if client is None:
            raise LookupError("unknown client")
        now = time.time()
        key_id, secret = secrets.token_hex(6), secrets.token_urlsafe(32)
        key = ServiceKey(
            key_id=key_id,
            secret_hash=hash_secret(secret),
            client_id=client_id,
            created_at=now,
            expires_at=min(now + days * _DAY, client.expires_at),
        )
        await self._store.put(key_id, key.model_dump(), collection=_KEYS)
        return f"{SERVICE_KEY_PREFIX}{key_id}.{secret}"

    async def revoke_service_key(self, key_id: str) -> bool:
        return await self._store.delete(key_id, collection=_KEYS)

    async def authenticate_service_key(self, raw_key: str) -> MachineClient | None:
        if not raw_key.startswith(SERVICE_KEY_PREFIX) or "." not in raw_key:
            return None
        key_id, _, secret = raw_key[len(SERVICE_KEY_PREFIX):].partition(".")
        raw = await self._store.get(key_id, collection=_KEYS)
        key = ServiceKey.model_validate(raw) if raw else None
        ok = hmac.compare_digest(hash_secret(secret), key.secret_hash if key else hash_secret("dummy"))
        if not (key and ok and key.expires_at > time.time()):
            return None
        client = await self.get(key.client_id)
        return client if client and client.active() else None

    # -- internals -------------------------------------------------------
    async def _save(self, client: MachineClient) -> None:
        await self._store.put(client.client_id, client.model_dump(mode="json"), collection=_CLIENTS)

    async def _index_add(self, client_id: str) -> None:
        ids = (await self._store.get(_INDEX, collection=_CLIENTS) or {}).get("ids", [])
        await self._store.put(_INDEX, {"ids": [*ids, client_id]}, collection=_CLIENTS)

    async def _index_remove(self, client_id: str) -> None:
        ids = (await self._store.get(_INDEX, collection=_CLIENTS) or {}).get("ids", [])
        await self._store.put(_INDEX, {"ids": [i for i in ids if i != client_id]}, collection=_CLIENTS)
