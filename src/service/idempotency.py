"""Idempotency for write tools: same key + same arguments replays the stored result."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from key_value.aio.protocols.key_value import AsyncKeyValue

_COLLECTION = "idempotency"


class IdempotencyConflict(Exception):
    """The key was already used with different arguments."""


class IdempotencyStore:
    """Backed by the shared (Redis) store so replicas see each other's keys.

    Concurrent duplicates are serialized per key inside one process only; the
    shared store has no atomic set-if-absent, so two replicas receiving the
    same key at the same instant can both execute. Documented limitation.
    """

    def __init__(self, store: AsyncKeyValue, ttl_seconds: int) -> None:
        self._store = store
        self._ttl = ttl_seconds
        self._locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    def scope(tenant: str, actor: str, tool: str, key: str) -> str:
        return hashlib.sha256(f"{tenant}\x1f{actor}\x1f{tool}\x1f{key}".encode()).hexdigest()

    def lock(self, scope: str) -> asyncio.Lock:
        return self._locks.setdefault(scope, asyncio.Lock())

    def release(self, scope: str) -> None:
        lock = self._locks.get(scope)
        if lock is not None and not lock.locked():
            self._locks.pop(scope, None)

    async def replay(self, scope: str, args_digest: str) -> dict[str, Any] | None:
        record = await self._store.get(scope, collection=_COLLECTION)
        if record is None:
            return None
        if record.get("args") != args_digest:
            raise IdempotencyConflict
        return dict(record["result"])

    async def save(self, scope: str, args_digest: str, result: dict[str, Any]) -> None:
        await self._store.put(
            scope, {"args": args_digest, "result": result}, collection=_COLLECTION, ttl=self._ttl
        )
