from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from config.toolsets import Toolset


class PrincipalType(StrEnum):
    USER = "user"
    MACHINE = "machine"


@dataclass(frozen=True, slots=True)
class Principal:
    """Verified caller identity. tenant_id is never taken from tool arguments."""

    type: PrincipalType
    tenant_id: str
    subject: str
    toolsets: frozenset[Toolset] | None = None  # None = every enabled toolset (users)
    repo_allowlist: frozenset[str] = field(default_factory=frozenset)  # empty = no restriction
    installation_id: int | None = None  # machine principals: the GitHub App installation
    login: str | None = None  # users: GitHub login, for display only (never used for authorization)

    @property
    def actor(self) -> str:
        return f"{self.type.value}:{self.subject}"
