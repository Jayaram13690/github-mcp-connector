"""Protected-branch guard: refuse connector writes to branches matching configured patterns."""

from __future__ import annotations

from collections.abc import Iterable
from fnmatch import fnmatchcase

from policy.errors import PolicyDenied


class BranchGuard:
    """Glob patterns, case-sensitive like git (``main``, ``release/*``). Empty list = guard off."""

    def __init__(self, patterns: Iterable[str]) -> None:
        self._patterns = tuple(patterns)

    def is_protected(self, branch: str) -> bool:
        return any(fnmatchcase(branch, pattern) for pattern in self._patterns)

    def ensure_writable(self, branch: str) -> None:
        if self.is_protected(branch):
            raise PolicyDenied(
                f"Branch '{branch}' is protected by connector policy. "
                "Create a feature branch and write there, then open a pull request.",
                "protected_branch",
            )
