from __future__ import annotations

import base64
import binascii
from typing import Any
from urllib.parse import quote

from github import dto
from github.errors import GitHubError
from service.base import BaseService


def _repo_path(owner: str, repo: str) -> str:
    return f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"


class ReposService(BaseService):
    async def get_file_contents(
        self, token: str, owner: str, repo: str, path: str, ref: str | None
    ) -> dict[str, Any]:
        url = f"{_repo_path(owner, repo)}/contents/{quote(path, safe='/')}"
        data = await self._api.get_json(token, url, {"ref": ref} if ref else None)
        if isinstance(data, list):  # directory listing
            return {
                "type": "dir",
                "path": path,
                "entries": [dto.project(e, dto.TREE_ENTRY) for e in data[: self._settings.max_page_size * 4]],
            }
        if data.get("type") != "file" or data.get("encoding") != "base64":
            return {"type": data.get("type"), "path": path, "note": "Content is not a readable text file."}
        try:
            text = base64.b64decode(data.get("content", "")).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as exc:
            raise GitHubError("File is binary or not valid UTF-8.") from exc
        return {
            "type": "file",
            "path": data.get("path"),
            "sha": data.get("sha"),
            "size": data.get("size"),
            "content": dto.untrusted_text(text, self._settings.max_response_chars),
        }

    async def get_commit(self, token: str, owner: str, repo: str, ref: str) -> dict[str, Any]:
        data = await self._api.get_json(token, f"{_repo_path(owner, repo)}/commits/{quote(ref, safe='')}")
        out = dto.project(data, dto.COMMIT)
        out["files"] = [dto.project(f, dto.PULL_FILE) for f in (data.get("files") or [])[:100]]
        return out

    async def list_commits(
        self, token: str, owner: str, repo: str, sha: str | None, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token, f"{_repo_path(owner, repo)}/commits", self._params(page, per_page, sha=sha)
        )
        return self._page(data, dto.COMMIT, page, self._size(per_page))

    async def list_branches(
        self, token: str, owner: str, repo: str, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(token, f"{_repo_path(owner, repo)}/branches", self._params(page, per_page))
        return self._page(data, dto.BRANCH, page, self._size(per_page))

    async def list_tags(
        self, token: str, owner: str, repo: str, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(token, f"{_repo_path(owner, repo)}/tags", self._params(page, per_page))
        return self._page(data, dto.TAG, page, self._size(per_page))

    async def list_releases(
        self, token: str, owner: str, repo: str, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(token, f"{_repo_path(owner, repo)}/releases", self._params(page, per_page))
        return self._page(data, dto.RELEASE, page, self._size(per_page))

    async def get_latest_release(self, token: str, owner: str, repo: str) -> dict[str, Any]:
        data = await self._api.get_json(token, f"{_repo_path(owner, repo)}/releases/latest")
        out = dto.project(data, dto.RELEASE)
        out["body"] = dto.untrusted_text(data.get("body"), self._settings.max_response_chars)
        return out

    async def search_repositories(self, token: str, query: str, page: int, per_page: int | None) -> dict[str, Any]:
        data = await self._api.get_json(token, "/search/repositories", self._params(page, per_page, q=query))
        out = self._page(data.get("items", []), dto.REPO, page, self._size(per_page))
        out["total_count"] = data.get("total_count")
        return out

    async def search_code(self, token: str, query: str, page: int, per_page: int | None) -> dict[str, Any]:
        data = await self._api.get_json(token, "/search/code", self._params(page, per_page, q=query))
        out = self._page(data.get("items", []), dto.CODE_HIT, page, self._size(per_page))
        out["total_count"] = data.get("total_count")
        return out

    async def get_repository_tree(
        self, token: str, owner: str, repo: str, tree_sha: str, recursive: bool
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token,
            f"{_repo_path(owner, repo)}/git/trees/{quote(tree_sha, safe='')}",
            {"recursive": "1"} if recursive else None,
        )
        cap = self._settings.max_page_size * 20
        entries = data.get("tree", [])
        return {
            "sha": data.get("sha"),
            "entries": [dto.project(e, dto.TREE_ENTRY) for e in entries[:cap]],
            "truncated": bool(data.get("truncated")) or len(entries) > cap,
        }
