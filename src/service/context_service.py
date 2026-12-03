from __future__ import annotations

from typing import Any

from github import dto
from service.base import BaseService


class ContextService(BaseService):
    async def get_me(self, token: str) -> dict[str, Any]:
        data = await self._api.get_json(token, "/user")
        return dto.project(data, {**dto.USER, "name": "name", "html_url": "html_url"})

    async def get_teams(self, token: str, org: str) -> dict[str, Any]:
        data = await self._api.get_json(token, f"/orgs/{org}/teams", self._params())
        return self._page(data, dto.TEAM, 1, self._size(None))

    async def get_team_members(self, token: str, org: str, team_slug: str) -> dict[str, Any]:
        data = await self._api.get_json(token, f"/orgs/{org}/teams/{team_slug}/members", self._params())
        return self._page(data, dto.USER, 1, self._size(None))
