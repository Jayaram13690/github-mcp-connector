from __future__ import annotations

from typing import Any

from github import dto
from service.base import BaseService


class IssuesService(BaseService):
    async def list_issues(
        self, token: str, owner: str, repo: str, state: str, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token, f"/repos/{owner}/{repo}/issues", self._params(page, per_page, state=state)
        )
        # The issues endpoint also returns pull requests; hide them here.
        issues = [i for i in data if "pull_request" not in i]
        out = self._page(issues, dto.ISSUE, page, self._size(per_page))
        out["has_more"] = len(data) >= self._size(per_page)  # raw count, before PR filtering
        return out

    async def get_issue(self, token: str, owner: str, repo: str, number: int) -> dict[str, Any]:
        data = await self._api.get_json(token, f"/repos/{owner}/{repo}/issues/{number}")
        out = dto.project(data, dto.ISSUE)
        out["labels"] = [label.get("name") for label in data.get("labels", []) if isinstance(label, dict)]
        out["body"] = dto.untrusted_text(data.get("body"), self._settings.max_response_chars)
        return out

    async def get_issue_comments(
        self, token: str, owner: str, repo: str, number: int, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token, f"/repos/{owner}/{repo}/issues/{number}/comments", self._params(page, per_page)
        )
        items = []
        for c in data:
            row = dto.project(c, dto.COMMENT)
            row["body"] = dto.untrusted_text(c.get("body"), self._settings.max_response_chars // 10)
            items.append(row)
        return {"items": items, "page": page, "has_more": len(items) >= self._size(per_page)}

    async def search_issues(self, token: str, query: str, page: int, per_page: int | None) -> dict[str, Any]:
        data = await self._api.get_json(
            token, "/search/issues", self._params(page, per_page, q=f"{query} is:issue")
        )
        out = self._page(data.get("items", []), dto.ISSUE, page, self._size(per_page))
        out["total_count"] = data.get("total_count")
        return out
