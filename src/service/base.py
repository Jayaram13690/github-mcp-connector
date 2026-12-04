"""Shared service plumbing: repository paths, pagination caps and response shaping."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from config import Settings
from github import GitHubApi
from github.dto import Spec, project


def repo_path(owner: str, repo: str) -> str:
    return f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"


class BaseService:
    def __init__(self, api: GitHubApi, settings: Settings) -> None:
        self._api = api
        self._settings = settings

    def _size(self, per_page: int | None) -> int:
        return min(per_page or self._settings.max_page_size, self._settings.max_page_size)

    def _params(self, page: int = 1, per_page: int | None = None, **extra: Any) -> dict[str, Any]:
        params: dict[str, Any] = {"page": page, "per_page": self._size(per_page)}
        params.update({k: v for k, v in extra.items() if v is not None})
        return params

    @staticmethod
    def _page(items: list[dict[str, Any]], spec: Spec, page: int, per_page: int) -> dict[str, Any]:
        rows = [project(i, spec) for i in items]
        return {"items": rows, "page": page, "has_more": len(rows) >= per_page}
