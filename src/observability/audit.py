"""Audit stream: one structured record per tool invocation."""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

_audit = logging.getLogger("github_mcp.audit")


def args_hash(arguments: dict[str, Any]) -> str:
    """Hash of normalized arguments (never the raw values)."""
    canonical = json.dumps(arguments, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def record_tool_call(
    *, actor: str, tenant: str, toolset: str, tool: str, risk: str, outcome: str, args_digest: str
) -> None:
    _audit.info(
        "tool_call",
        extra={
            "actor": actor,
            "tenant": tenant,
            "toolset": toolset,
            "tool": tool,
            "risk": risk,
            "outcome": outcome,
            "args_hash": args_digest,
        },
    )
