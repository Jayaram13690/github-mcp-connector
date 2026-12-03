"""Tool runtime: every invocation is authenticated, policy-checked, audited and error-mapped."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from auth import AuthenticationError, TokenSource
from config import TOOLSET_RISK, Risk, Toolset
from github.errors import GitHubError
from observability import args_hash, record_tool_call
from policy import ALL_CALLERS, PolicyDenied, PolicyEngine, Principal
from policy.approvals import ApprovalService
from service import Services
from service.idempotency import IdempotencyConflict, IdempotencyStore

log = logging.getLogger("github_mcp.tools")

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True)


class ToolRuntime:
    """Authorization runs here, in code, at every invocation (the model is untrusted)."""

    def __init__(
        self,
        token_source: TokenSource,
        policy: PolicyEngine,
        idempotency: IdempotencyStore | None = None,
        approvals: ApprovalService | None = None,
    ) -> None:
        self._tokens = token_source
        self._policy = policy
        self._idempotency = idempotency
        self._approvals = approvals

    def visible(self, toolset: Toolset, callers: frozenset = ALL_CALLERS) -> Callable[[Any], bool]:
        """Per-principal visibility: a tool the caller's policy denies is hidden and uncallable.

        ``callers`` is the set of caller types the tool supports (recorded in docs/TOOLSET_MATRIX.md). A tool
        that cannot work for a caller type, for example one that calls user-scoped GitHub endpoints that
        installation tokens cannot reach, is hidden from that type.

        Unauthenticated callers pass here so that invocation reports the real error;
        over HTTP they are already rejected by the auth layer.
        """
        risk = TOOLSET_RISK[toolset]

        def check(_: Any) -> bool:
            try:
                principal = self._tokens.principal()
            except AuthenticationError:
                return True
            if principal.type not in callers:
                return False
            return self._policy.decide(principal, toolset, risk).allowed

        return check

    async def run_local(
        self, toolset: Toolset, tool: str, build: Callable[[Principal], dict[str, Any]]
    ) -> dict[str, Any]:
        """For tools that only describe the verified caller: policy and audit apply,
        but no GitHub call is made and no installation token is minted."""
        try:
            principal = self._tokens.principal()
        except AuthenticationError as exc:
            raise ToolError("Authentication required.") from exc
        decision = self._policy.decide(principal, toolset, Risk.READ)
        outcome = "ok" if decision.allowed else "denied"
        record_tool_call(
            actor=principal.actor, tenant=principal.tenant_id, toolset=toolset.value, tool=tool,
            risk=Risk.READ.value, outcome=outcome, args_digest=args_hash({}),
        )
        if not decision.allowed:
            raise ToolError(f"Not permitted: {decision.reason}.")
        return build(principal)

    async def run(
        self,
        toolset: Toolset,
        tool: str,
        call: Callable[[str], Awaitable[dict[str, Any]]],
        *,
        repo: str | None = None,
        arguments: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        approval_id: str | None = None,
        preview: str | None = None,
        precheck: Callable[[str], Awaitable[Any]] | None = None,
        callers: frozenset = ALL_CALLERS,
    ) -> dict[str, Any]:
        risk = TOOLSET_RISK[toolset]
        arguments = arguments or {}
        digest = args_hash(arguments)  # excludes idempotency_key and approval_id on purpose
        try:
            principal = self._tokens.principal()
        except AuthenticationError as exc:
            raise ToolError("Authentication required.") from exc

        def audit(outcome: str) -> None:
            record_tool_call(
                actor=principal.actor,
                tenant=principal.tenant_id,
                toolset=toolset.value,
                tool=tool,
                risk=risk.value,
                outcome=outcome,
                args_digest=digest,
            )

        if principal.type not in callers:  # defense in depth behind visibility
            audit("denied:caller_not_supported")
            raise ToolError(f"Not permitted: this tool is not available to {principal.type.value} callers.")

        decision = self._policy.decide(principal, toolset, risk, repo)
        if not decision.allowed:
            audit("denied")
            raise ToolError(f"Not permitted: {decision.reason}.")

        if risk is Risk.READ:
            return await self._execute(call, audit)

        # -- write / destructive tiers -------------------------------------------------
        if self._idempotency is None or idempotency_key is None:
            audit("denied")
            raise ToolError("Not permitted: write tools require an idempotency key.")
        scope = self._idempotency.scope(principal.tenant_id, principal.actor, tool, idempotency_key)
        try:
            async with self._idempotency.lock(scope):
                stored = await self._idempotency.replay(scope, digest)
                if stored is not None:
                    audit("replay")
                    return {**stored, "idempotent_replay": True}

                if precheck is not None:  # refuse before an approval is even offered
                    await self._execute(precheck, audit, record_ok=False)

                if risk is Risk.DESTRUCTIVE:
                    pending = await self._require_approval(
                        principal.tenant_id, principal.actor, tool, digest, approval_id, preview, audit
                    )
                    if pending is not None:
                        return pending

                result = await self._execute(call, audit)
                await self._idempotency.save(scope, digest, result)
                return result
        except IdempotencyConflict:
            audit("denied:idempotency_conflict")
            raise ToolError("This idempotency key was already used with different arguments.") from None
        finally:
            self._idempotency.release(scope)

    async def _require_approval(
        self,
        tenant: str,
        actor: str,
        tool: str,
        digest: str,
        approval_id: str | None,
        preview: str | None,
        audit: Callable[[str], None],
    ) -> dict[str, Any] | None:
        if self._approvals is None:
            audit("denied")
            raise ToolError("Not permitted: approvals are not configured.")
        if approval_id is None:
            approval = await self._approvals.request(tenant=tenant, actor=actor, tool=tool, args_digest=digest)
            audit("approval_requested")
            return {
                "approval_required": True,
                "approval_id": approval.approval_id,
                "expires_in_seconds": approval.expires_in_seconds,
                "action": preview or tool,
                "next_step": (
                    "Nothing has been changed. Show this action to the user. Only if they explicitly "
                    "confirm, call the same tool again with identical arguments plus this approval_id."
                ),
            }
        if not await self._approvals.consume(approval_id, tenant=tenant, actor=actor, tool=tool, args_digest=digest):
            audit("denied:approval_invalid")
            raise ToolError("Approval is invalid, expired, already used, or the arguments changed.")
        return None

    async def _execute(
        self, call: Callable[[str], Awaitable[Any]], audit: Callable[[str], None], record_ok: bool = True
    ) -> Any:
        try:
            caller = await self._tokens.current()
            result = await call(caller.github_token)
        except AuthenticationError as exc:
            audit("error:auth")
            raise ToolError("Authentication required.") from exc
        except PolicyDenied as exc:
            audit(f"denied:{exc.code}")
            raise ToolError(exc.safe_message) from exc
        except GitHubError as exc:
            audit(f"error:{exc.status or 'upstream'}")
            raise ToolError(exc.safe_message) from exc
        if record_ok:
            audit("ok")
        return result


class ScopedMCP:
    """Registers tools with the toolset's per-principal visibility check attached."""

    def __init__(self, mcp: FastMCP, runtime: ToolRuntime, toolset: Toolset, allow_unverified: bool = False) -> None:
        self._mcp = mcp
        self._runtime = runtime
        self._toolset = toolset
        self._allow_unverified = allow_unverified

    def tool(self, *args: Any, callers: frozenset = ALL_CALLERS, verified: bool = True, **kwargs: Any) -> Any:
        """Register a tool. ``verified=False`` tools (never exercised against real GitHub) are only
        registered when ENABLE_UNVERIFIED_TOOLS is on."""
        if not verified and not self._allow_unverified:
            return lambda fn: fn  # not registered: it cannot be seen or called
        return self._mcp.tool(*args, auth=self._runtime.visible(self._toolset, callers), **kwargs)


@dataclass(frozen=True, slots=True)
class ToolDeps:
    mcp: FastMCP | ScopedMCP
    runtime: ToolRuntime
    services: Services
