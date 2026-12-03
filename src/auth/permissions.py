"""Least-privilege GitHub App permissions for an installation token, derived from toolsets."""

from __future__ import annotations

from collections.abc import Iterable

from config.toolsets import Toolset

_LEVEL = {"read": 1, "write": 2}

TOOLSET_PERMISSIONS: dict[Toolset, dict[str, str]] = {
    Toolset.CONTEXT: {"metadata": "read"},
    Toolset.REPOS: {"metadata": "read", "contents": "read"},
    Toolset.GIT: {"metadata": "read", "contents": "read"},
    Toolset.ISSUES: {"metadata": "read", "issues": "read"},
    Toolset.PULL_REQUESTS: {"metadata": "read", "pull_requests": "read"},
    Toolset.ACTIONS: {"metadata": "read", "actions": "read"},
    Toolset.REPOS_WRITE: {"contents": "write"},
    Toolset.ISSUES_WRITE: {"issues": "write"},
    # contents: write because GitHub requires it for a GitHub App to call update-branch (it merges into the head branch).
    Toolset.PULL_REQUESTS_WRITE: {"pull_requests": "write", "contents": "write"},
    Toolset.ACTIONS_WRITE: {"actions": "write"},
    Toolset.REPOS_DESTRUCTIVE: {"contents": "write"},
    Toolset.PULL_REQUESTS_DESTRUCTIVE: {"pull_requests": "write", "contents": "write"},
}


def permissions_for(toolsets: Iterable[Toolset]) -> dict[str, str]:
    """Union of the permissions the toolsets need, taking the highest level per permission."""
    merged: dict[str, str] = {}
    for toolset in toolsets:
        for name, level in TOOLSET_PERMISSIONS[toolset].items():
            if _LEVEL[level] > _LEVEL.get(merged.get(name, ""), 0):
                merged[name] = level
    return merged
