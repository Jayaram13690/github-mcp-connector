"""Opt-in log of outbound GitHub calls (LOG_GITHUB_CALLS=true). Used to record which permission each endpoint needs.

Logs method, path, status and GitHub's x-accepted-github-permissions header. It never sees tokens, request or
response bodies, or query strings: the client only passes an allowlist of headers and the bare path. The record carries
the request ID like every other log line, so it can be matched to the audit line of the tool call that caused it.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

_log = logging.getLogger("github_mcp.github_calls")


def log_github_call(method: str, path: str, status: int, headers: Mapping[str, str]) -> None:
    _log.info(
        "github_call",
        extra={
            "method": method,
            "path": path,
            "status": status,
            "accepted_permissions": headers.get("x-accepted-github-permissions"),
        },
    )
