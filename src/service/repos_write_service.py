from __future__ import annotations

import base64
from typing import Any
from urllib.parse import quote

from github import dto
from github.errors import GitHubError
from service.base import BaseService
from service.branch_guard import BranchGuard

_COMMIT_RESULT = {"sha": "commit.sha", "html_url": "commit.html_url"}
_CONTENT_RESULT = {"path": "content.path", "sha": "content.sha", "html_url": "content.html_url"}


def _repo(owner: str, repo: str) -> str:
    return f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"


class RepoWriteService(BaseService):
    def __init__(self, api: Any, settings: Any, guard: BranchGuard | None = None) -> None:
        super().__init__(api, settings)
        self._guard = guard or BranchGuard(settings.protected_branches)

    async def _target_branch(self, token: str, owner: str, repo: str, branch: str | None) -> str:
        """The branch a commit will really land on: an omitted branch means the repo's default."""
        if branch:
            return branch
        return (await self._api.get_json(token, _repo(owner, repo)))["default_branch"]

    async def check_branch_writable(self, token: str, owner: str, repo: str, branch: str | None) -> None:
        """Pre-flight run before an approval preview, so nobody approves an action that will be refused."""
        self._guard.ensure_writable(await self._target_branch(token, owner, repo, branch))

    # -- W tier ---------------------------------------------------------------
    async def create_branch(
        self, token: str, owner: str, repo: str, branch: str, from_branch: str | None
    ) -> dict[str, Any]:
        self._guard.ensure_writable(branch)  # also stops creating a ref named like a protected branch
        base = from_branch
        if base is None:
            base = (await self._api.get_json(token, _repo(owner, repo)))["default_branch"]
        ref = await self._api.get_json(token, f"{_repo(owner, repo)}/git/ref/heads/{quote(base, safe='/')}")
        created = await self._api.send_json(
            token,
            "POST",
            f"{_repo(owner, repo)}/git/refs",
            {"ref": f"refs/heads/{branch}", "sha": ref["object"]["sha"]},
        )
        return {"branch": branch, "from": base, "sha": created["object"]["sha"]}

    async def create_or_update_file(
        self,
        token: str,
        owner: str,
        repo: str,
        path: str,
        content: str,
        message: str,
        branch: str | None,
        sha: str | None,
    ) -> dict[str, Any]:
        self._guard.ensure_writable(await self._target_branch(token, owner, repo, branch))
        raw = content.encode("utf-8")
        if len(raw) > self._settings.max_file_bytes:
            raise GitHubError(f"File exceeds the {self._settings.max_file_bytes} byte limit.")
        body: dict[str, Any] = {"message": message, "content": base64.b64encode(raw).decode()}
        if branch:
            body["branch"] = branch
        if sha:
            body["sha"] = sha  # required by GitHub when updating an existing file
        data = await self._api.send_json(
            token, "PUT", f"{_repo(owner, repo)}/contents/{quote(path, safe='/')}", body
        )
        return {"file": dto.project(data, _CONTENT_RESULT), "commit": dto.project(data, _COMMIT_RESULT)}

    async def fork_repository(
        self, token: str, owner: str, repo: str, organization: str | None
    ) -> dict[str, Any]:
        data = await self._api.send_json(
            token, "POST", f"{_repo(owner, repo)}/forks", {"organization": organization} if organization else {}
        )
        return dto.project(data, dto.REPO)

    # -- D tier ---------------------------------------------------------------
    async def delete_file(
        self, token: str, owner: str, repo: str, path: str, message: str, branch: str | None, sha: str
    ) -> dict[str, Any]:
        self._guard.ensure_writable(await self._target_branch(token, owner, repo, branch))
        body: dict[str, Any] = {"message": message, "sha": sha}
        if branch:
            body["branch"] = branch
        data = await self._api.send_json(
            token, "DELETE", f"{_repo(owner, repo)}/contents/{quote(path, safe='/')}", body
        )
        return {"deleted": path, "commit": dto.project(data, _COMMIT_RESULT)}

    async def create_repository(
        self, token: str, name: str, org: str | None, description: str | None, private: bool
    ) -> dict[str, Any]:
        path = f"/orgs/{quote(org, safe='')}/repos" if org else "/user/repos"
        body: dict[str, Any] = {"name": name, "private": private}
        if description:
            body["description"] = description
        data = await self._api.send_json(token, "POST", path, body)
        return dto.project(data, dto.REPO)
