"""Toolset registry: add a toolset by creating one module and one entry below."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace

from config import Settings, Toolset
from tools import (
    actions_tools,
    actions_write_tools,
    context_tools,
    git_tools,
    issues_tools,
    issues_write_tools,
    pull_requests_destructive_tools,
    pull_requests_tools,
    pull_requests_write_tools,
    repos_destructive_tools,
    repos_tools,
    repos_write_tools,
)
from tools.base import ScopedMCP, ToolDeps

log = logging.getLogger("github_mcp.tools")

REGISTRY: dict[Toolset, Callable[[ToolDeps], None]] = {
    Toolset.CONTEXT: context_tools.register,
    Toolset.REPOS: repos_tools.register,
    Toolset.GIT: git_tools.register,
    Toolset.ISSUES: issues_tools.register,
    Toolset.PULL_REQUESTS: pull_requests_tools.register,
    Toolset.ACTIONS: actions_tools.register,
    Toolset.REPOS_WRITE: repos_write_tools.register,
    Toolset.ISSUES_WRITE: issues_write_tools.register,
    Toolset.PULL_REQUESTS_WRITE: pull_requests_write_tools.register,
    Toolset.ACTIONS_WRITE: actions_write_tools.register,
    Toolset.REPOS_DESTRUCTIVE: repos_destructive_tools.register,
    Toolset.PULL_REQUESTS_DESTRUCTIVE: pull_requests_destructive_tools.register,
}


def register_enabled_toolsets(deps: ToolDeps, settings: Settings) -> list[Toolset]:
    """Register only enabled toolsets. A disabled tool is not registered, so it cannot be called.

    Each toolset's tools also carry a per-principal visibility check (policy at list time).
    """
    registered: list[Toolset] = []
    for toolset, register in REGISTRY.items():
        if settings.toolset_enabled(toolset):
            scoped = replace(deps, mcp=ScopedMCP(deps.mcp, deps.runtime, toolset, settings.enable_unverified_tools))  # type: ignore[arg-type]
            register(scoped)
            registered.append(toolset)
    log.info("toolsets registered", extra={"toolsets": [t.value for t in registered]})
    return registered
