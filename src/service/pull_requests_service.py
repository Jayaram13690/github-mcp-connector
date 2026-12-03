from __future__ import annotations

from typing import Any

from github import dto
from service.base import BaseService


class PullRequestsService(BaseService):
    async def list_pull_requests(
        self, token: str, owner: str, repo: str, state: str, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token, f"/repos/{owner}/{repo}/pulls", self._params(page, per_page, state=state)
        )
        return self._page(data, dto.PULL, page, self._size(per_page))

    async def get_pull_request(self, token: str, owner: str, repo: str, number: int) -> dict[str, Any]:
        data = await self._api.get_json(token, f"/repos/{owner}/{repo}/pulls/{number}")
        out = dto.project(data, dto.PULL)
        out.update(
            {
                "mergeable": data.get("mergeable"),
                "additions": data.get("additions"),
                "deletions": data.get("deletions"),
                "changed_files": data.get("changed_files"),
                "body": dto.untrusted_text(data.get("body"), self._settings.max_response_chars),
            }
        )
        return out

    async def get_pull_request_files(
        self, token: str, owner: str, repo: str, number: int, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token, f"/repos/{owner}/{repo}/pulls/{number}/files", self._params(page, per_page)
        )
        return self._page(data, dto.PULL_FILE, page, self._size(per_page))

    async def get_pull_request_reviews(
        self, token: str, owner: str, repo: str, number: int, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token, f"/repos/{owner}/{repo}/pulls/{number}/reviews", self._params(page, per_page)
        )
        return self._page(data, dto.REVIEW, page, self._size(per_page))

    async def list_review_comments(
        self, token: str, owner: str, repo: str, number: int, page: int, per_page: int | None
    ) -> dict[str, Any]:
        """Inline review comments on the diff (not the PR conversation, and not review summaries)."""
        data = await self._api.get_json(
            token, f"/repos/{owner}/{repo}/pulls/{number}/comments", self._params(page, per_page)
        )
        items = []
        for c in data:
            row = dto.project(c, dto.REVIEW_COMMENT)
            row["body"] = dto.untrusted_text(c.get("body"), self._settings.max_response_chars // 10)
            items.append(row)
        return {"items": items, "page": page, "has_more": len(items) >= self._size(per_page)}

    async def search_pull_requests(self, token: str, query: str, page: int, per_page: int | None) -> dict[str, Any]:
        data = await self._api.get_json(token, "/search/issues", self._params(page, per_page, q=f"{query} is:pull-request"))
        out = self._page(data.get("items", []), dto.ISSUE, page, self._size(per_page))
        out["total_count"] = data.get("total_count")
        return out
