from __future__ import annotations

from typing import Any

from github import dto
from service.base import BaseService

_REPLY = {"id": "id", "html_url": "html_url", "created_at": "created_at"}


class PullRequestsWriteService(BaseService):
    async def create_pull_request(
        self, token: str, owner: str, repo: str, title: str, head: str, base: str, body: str | None, draft: bool
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"title": title, "head": head, "base": base, "draft": draft}
        if body:
            payload["body"] = body
        data = await self._api.send_json(token, "POST", f"/repos/{owner}/{repo}/pulls", payload)
        return dto.project(data, dto.PULL)

    async def update_pull_request(
        self, token: str, owner: str, repo: str, number: int, fields: dict[str, Any]
    ) -> dict[str, Any]:
        payload = {k: v for k, v in fields.items() if v is not None}
        data = await self._api.send_json(token, "PATCH", f"/repos/{owner}/{repo}/pulls/{number}", payload)
        return dto.project(data, dto.PULL)

    async def update_pull_request_branch(self, token: str, owner: str, repo: str, number: int) -> dict[str, Any]:
        data = await self._api.send_json(token, "PUT", f"/repos/{owner}/{repo}/pulls/{number}/update-branch", {})
        return {"status": "update_scheduled", "message": str(data.get("message", ""))[:200]}

    async def create_pull_request_review(
        self, token: str, owner: str, repo: str, number: int, event: str, body: str | None,
        comments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"event": event}
        if body:
            payload["body"] = body
        if comments:
            payload["comments"] = comments
        data = await self._api.send_json(token, "POST", f"/repos/{owner}/{repo}/pulls/{number}/reviews", payload)
        return dto.project(data, dto.REVIEW)

    async def add_reply_to_pull_request_comment(
        self, token: str, owner: str, repo: str, number: int, comment_id: int, body: str
    ) -> dict[str, Any]:
        data = await self._api.send_json(
            token, "POST", f"/repos/{owner}/{repo}/pulls/{number}/comments/{comment_id}/replies", {"body": body}
        )
        return dto.project(data, _REPLY)

    # -- D tier ---------------------------------------------------------------
    async def merge_pull_request(
        self,
        token: str,
        owner: str,
        repo: str,
        number: int,
        method: str,
        commit_title: str | None,
        commit_message: str | None,
        sha: str | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"merge_method": method}
        for key, value in (("commit_title", commit_title), ("commit_message", commit_message), ("sha", sha)):
            if value:
                payload[key] = value  # sha guards against merging a head that changed after review
        data = await self._api.send_json(token, "PUT", f"/repos/{owner}/{repo}/pulls/{number}/merge", payload)
        return {
            "merged": bool(data.get("merged")),
            "sha": data.get("sha"),
            "message": str(data.get("message", ""))[:200],
        }
