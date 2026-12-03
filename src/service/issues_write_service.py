from __future__ import annotations

from typing import Any
from urllib.parse import quote

from github import dto
from service.base import BaseService

_COMMENT_RESULT = {"id": "id", "html_url": "html_url", "created_at": "created_at"}
_LABEL = {"name": "name", "color": "color", "description": "description"}


def _drop_none(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in fields.items() if v is not None}


class IssuesWriteService(BaseService):
    async def add_issue_comment(self, token: str, owner: str, repo: str, number: int, body: str) -> dict[str, Any]:
        data = await self._api.send_json(
            token, "POST", f"/repos/{owner}/{repo}/issues/{number}/comments", {"body": body}
        )
        return dto.project(data, _COMMENT_RESULT)

    async def update_issue_comment(
        self, token: str, owner: str, repo: str, comment_id: int, body: str
    ) -> dict[str, Any]:
        data = await self._api.send_json(
            token, "PATCH", f"/repos/{owner}/{repo}/issues/comments/{comment_id}", {"body": body}
        )
        return dto.project(data, _COMMENT_RESULT)

    async def issue_write(
        self, token: str, owner: str, repo: str, method: str, number: int | None, fields: dict[str, Any]
    ) -> dict[str, Any]:
        payload = _drop_none(fields)
        if method == "create":
            data = await self._api.send_json(token, "POST", f"/repos/{owner}/{repo}/issues", payload)
        else:
            data = await self._api.send_json(token, "PATCH", f"/repos/{owner}/{repo}/issues/{number}", payload)
        return dto.project(data, dto.ISSUE)

    async def label_write(
        self, token: str, owner: str, repo: str, method: str, name: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        payload = _drop_none(fields)
        if method == "create":
            data = await self._api.send_json(token, "POST", f"/repos/{owner}/{repo}/labels", {"name": name, **payload})
        else:
            data = await self._api.send_json(
                token, "PATCH", f"/repos/{owner}/{repo}/labels/{quote(name, safe='')}", payload
            )
        return dto.project(data, _LABEL)
