from __future__ import annotations

from typing import Any

from config import Toolset
from github.validators import Slug
from tools.base import READ_ONLY, ToolDeps

TOOLSET = Toolset.CONTEXT


def register(d: ToolDeps) -> None:
    svc, rt = d.services.context, d.runtime

    @d.mcp.tool(name="get_me", description="Get the authenticated GitHub user.", annotations=READ_ONLY)
    async def get_me() -> dict[str, Any]:
        return await rt.run(TOOLSET, "get_me", lambda t: svc.get_me(t))

    @d.mcp.tool(name="get_teams", description="List teams in an organization.", annotations=READ_ONLY)
    async def get_teams(org: Slug) -> dict[str, Any]:
        return await rt.run(TOOLSET, "get_teams", lambda t: svc.get_teams(t, org), arguments={"org": org})

    @d.mcp.tool(name="get_team_members", description="List members of a team.", annotations=READ_ONLY)
    async def get_team_members(org: Slug, team_slug: Slug) -> dict[str, Any]:
        return await rt.run(
            TOOLSET,
            "get_team_members",
            lambda t: svc.get_team_members(t, org, team_slug),
            arguments={"org": org, "team_slug": team_slug},
        )
