"""Two-step approval for destructive (D-tier) tools.

Call 1 (no approval_id) returns a preview and an approval_id bound to
(tenant, actor, tool, normalized-argument hash) with a short expiry.
Call 2 must repeat the same arguments with that approval_id. The approval is
single-use. Any change to the arguments, actor or tool invalidates it.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

from key_value.aio.protocols.key_value import AsyncKeyValue

_COLLECTION = "approvals"


@dataclass(frozen=True, slots=True)
class Approval:
    approval_id: str
    expires_in_seconds: int


class ApprovalService:
    def __init__(self, store: AsyncKeyValue, ttl_seconds: int) -> None:
        self._store = store
        self._ttl = ttl_seconds

    async def request(self, *, tenant: str, actor: str, tool: str, args_digest: str) -> Approval:
        approval_id = secrets.token_urlsafe(24)
        await self._store.put(
            approval_id,
            {"tenant": tenant, "actor": actor, "tool": tool, "args": args_digest, "exp": time.time() + self._ttl},
            collection=_COLLECTION,
            ttl=self._ttl,
        )
        return Approval(approval_id, self._ttl)

    async def consume(self, approval_id: str, *, tenant: str, actor: str, tool: str, args_digest: str) -> bool:
        """Single-use: the record is deleted whether or not it matches."""
        record = await self._store.get(approval_id, collection=_COLLECTION)
        if record is None:
            return False
        await self._store.delete(approval_id, collection=_COLLECTION)
        return (
            record.get("exp", 0) > time.time()
            and secrets.compare_digest(str(record.get("tenant")), tenant)
            and secrets.compare_digest(str(record.get("actor")), actor)
            and secrets.compare_digest(str(record.get("tool")), tool)
            and secrets.compare_digest(str(record.get("args")), args_digest)
        )
