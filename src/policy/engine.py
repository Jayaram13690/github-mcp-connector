"""Deny-by-default policy: principal x toolset x repo allowlist x risk."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from config.toolsets import Risk, Toolset
from policy.principal import Principal, PrincipalType


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    reason: str = ""


class PolicyEngine(Protocol):
    def decide(
        self, principal: Principal, toolset: Toolset, risk: Risk, repo: str | None = None
    ) -> Decision: ...


class DefaultPolicyEngine:
    """Rules, in order (first failure wins):

    1. The toolset flag must be on (``enabled_toolsets``).
    2. A principal with an explicit toolset grant must have this toolset.
    3. Machine principals may use write tools only if an admin granted that toolset
       (rule 2, since machine grants are always explicit), and never destructive
       tools: those need a human to confirm the approval preview.
    4. Repository allowlists apply to every tier.
    """

    def __init__(self, enabled_toolsets: frozenset[Toolset]) -> None:
        self._enabled = enabled_toolsets

    def decide(
        self, principal: Principal, toolset: Toolset, risk: Risk, repo: str | None = None
    ) -> Decision:
        if toolset not in self._enabled:
            return Decision(False, "toolset disabled")
        if principal.toolsets is not None and toolset not in principal.toolsets:
            return Decision(False, "toolset not granted to principal")
        if principal.type is PrincipalType.MACHINE:
            if principal.toolsets is None:
                return Decision(False, "machine principal has no toolset grant")
            if risk is Risk.DESTRUCTIVE:
                return Decision(False, "destructive tools require a human approval")
        if repo is not None and principal.repo_allowlist and repo.lower() not in principal.repo_allowlist:
            return Decision(False, "repository not in allowlist")
        return Decision(True)
