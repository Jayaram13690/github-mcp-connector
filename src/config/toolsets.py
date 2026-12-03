"""Toolset and risk vocabulary shared by config, policy and tools."""

from __future__ import annotations

from enum import StrEnum


class Risk(StrEnum):
    READ = "R"
    WRITE = "W"  # reversible write
    DESTRUCTIVE = "D"  # destructive or hard to undo; needs approval


class Toolset(StrEnum):
    CONTEXT = "context"
    REPOS = "repos"
    GIT = "git"
    ISSUES = "issues"
    PULL_REQUESTS = "pull_requests"
    ACTIONS = "actions"
    REPOS_WRITE = "repos_write"
    ISSUES_WRITE = "issues_write"
    PULL_REQUESTS_WRITE = "pull_requests_write"
    ACTIONS_WRITE = "actions_write"
    REPOS_DESTRUCTIVE = "repos_destructive"
    PULL_REQUESTS_DESTRUCTIVE = "pull_requests_destructive"


TOOLSET_RISK: dict[Toolset, Risk] = {
    **dict.fromkeys(
        (Toolset.CONTEXT, Toolset.REPOS, Toolset.GIT, Toolset.ISSUES, Toolset.PULL_REQUESTS, Toolset.ACTIONS),
        Risk.READ,
    ),
    **dict.fromkeys(
        (Toolset.REPOS_WRITE, Toolset.ISSUES_WRITE, Toolset.PULL_REQUESTS_WRITE, Toolset.ACTIONS_WRITE),
        Risk.WRITE,
    ),
    **dict.fromkeys((Toolset.REPOS_DESTRUCTIVE, Toolset.PULL_REQUESTS_DESTRUCTIVE), Risk.DESTRUCTIVE),
}

READ_TOOLSETS = frozenset(t for t, r in TOOLSET_RISK.items() if r is Risk.READ)
