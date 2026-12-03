"""Exact redirect-URI allowlist (no fragments, no open redirects)."""

from __future__ import annotations

import re
from collections.abc import Iterable

CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"

ALLOWED_REDIRECT_PATTERNS: tuple[str, ...] = (
    CLAUDE_CALLBACK,
    "http://localhost:*/callback",
    "http://127.0.0.1:*/callback",
    "http://localhost:*/oauth/callback",
    "http://127.0.0.1:*/oauth/callback",
)


def _compile(pattern: str) -> re.Pattern[str]:
    # '*' matches only a numeric port, never arbitrary text.
    return re.compile("^" + re.escape(pattern).replace(r"\*", r"\d{1,5}") + "$")


def redirect_uri_allowed(uri: str, extra: Iterable[str] = ()) -> bool:
    if "#" in uri or any(ch.isspace() for ch in uri):
        return False
    return any(_compile(p).match(uri) for p in (*ALLOWED_REDIRECT_PATTERNS, *extra))
