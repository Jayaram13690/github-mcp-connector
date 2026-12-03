from __future__ import annotations

from typing import Any

from config import Toolset
from github.validators import Slug
from policy import USER_ONLY, Principal, PrincipalType
from tools.base import READ_ONLY, ToolDeps

TOOLSET = Toolset.CONTEXT


def describe_principal(principal: Principal) -> dict[str, Any]:
    """What the connector knows about the verified caller. Contains no credentials."""
    if principal.type is PrincipalType.MACHINE:
        return {
            "type": "machine",
            "client_id": principal.subject.removeprefix("client:"),
            "tenant": principal.tenant_id,
            "installation_id": principal.installation_id,
            "repositories": sorted(principal.repo_allowlist),
            "toolsets": sorted(t.value for t in (principal.toolsets or ())),
            "note": "Acts as the GitHub App through an installation token limited to these repositories. "
            "User-only tools (get_me, get_teams, get_team_members) are not available to machine clients.",
        }
    return {
        "type": "user",
        "login": principal.login,
        "github_id": principal.subject,
        "tenant": principal.tenant_id,
        "note": "Acts as this GitHub user, within what the GitHub App is installed on.",
    }


def register(d: ToolDeps) -> None:
    svc, rt = d.services.context, d.runtime

    @d.mcp.tool(
        name="whoami",
        description=(
            "Describe the identity this connection acts as: a signed-in user (login) or a machine client "
            "(client id, allowed repositories, granted toolsets). Makes no GitHub call."
        ),
        annotations=READ_ONLY,
    )
    async def whoami() -> dict[str, Any]:
        return await rt.run_local(TOOLSET, "whoami", describe_principal)

    @d.mcp.tool(
        name="get_me", description="Get the authenticated GitHub user (signed-in users only).",
        annotations=READ_ONLY, callers=USER_ONLY,
    )
    async def get_me() -> dict[str, Any]:
        return await rt.run(TOOLSET, "get_me", lambda t: svc.get_me(t), callers=USER_ONLY)

    @d.mcp.tool(
        name="get_teams", description="List teams in an organization (signed-in users only).",
        annotations=READ_ONLY, callers=USER_ONLY,
    )
    async def get_teams(org: Slug) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "get_teams", lambda t: svc.get_teams(t, org), arguments={"org": org}, callers=USER_ONLY
        )

    @d.mcp.tool(
        name="get_team_members", description="List members of a team (signed-in users only).",
        annotations=READ_ONLY, callers=USER_ONLY,
    )
    async def get_team_members(org: Slug, team_slug: Slug) -> dict[str, Any]:
        return await rt.run(
            TOOLSET,
            "get_team_members",
            lambda t: svc.get_team_members(t, org, team_slug),
            arguments={"org": org, "team_slug": team_slug},
            callers=USER_ONLY,
        )
