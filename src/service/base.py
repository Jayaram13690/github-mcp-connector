"""Shared service plumbing: pagination caps and response shaping."""

from __future__ import annotations

from typing import Any

from config import Settings
from github import GitHubApi
from github.dto import Spec, project


class BaseService:
    def __init__(self, api: GitHubApi, settings: Settings) -> None:
        self._api = api
        self._settings = settings

    def _params(self, page: int = 1, per_page: int | None = None, **extra: Any) -> dict[str, Any]:
        size = min(per_page or self._settings.max_page_size, self._settings.max_page_size)
        params: dict[str, Any] = {"page": page, "per_page": size}
        params.update({k: v for k, v in extra.items() if v is not None})
        return params

    @staticmethod
    def _page(items: list[dict[str, Any]], spec: Spec, page: int, per_page: int) -> dict[str, Any]:
        rows = [project(i, spec) for i in items]
        return {"items": rows, "page": page, "has_more": len(rows) >= per_page}

    def _size(self, per_page: int | None) -> int:
        return min(per_page or self._settings.max_page_size, self._settings.max_page_size)
