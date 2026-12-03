from __future__ import annotations

from typing import Any

from config import Toolset
from github.validators import (
    Branch,
    CommitMessage,
    FileContent,
    IdempotencyKey,
    Owner,
    Path,
    Repo,
    Sha,
)
from tools.base import WRITE, ToolDeps

TOOLSET = Toolset.REPOS_WRITE


def register(d: ToolDeps) -> None:
    svc, rt, mcp = d.services.repos_write, d.runtime, d.mcp

    @mcp.tool(
        name="create_branch",
        description="Create a branch from another branch (default: the repository's default branch).",
        annotations=WRITE,
    )
    async def create_branch(
        owner: Owner, repo: Repo, branch: Branch, idempotency_key: IdempotencyKey, from_branch: Branch | None = None
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "create_branch", lambda t: svc.create_branch(t, owner, repo, branch, from_branch),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "branch": branch, "from_branch": from_branch},
        )

    @mcp.tool(
        name="create_or_update_file",
        description=(
            "Create or update ONE file with a commit. To update an existing file pass its current blob "
            "sha (from get_file_contents). Content is UTF-8 text."
        ),
        annotations=WRITE,
    )
    async def create_or_update_file(
        owner: Owner, repo: Repo, path: Path, content: FileContent, message: CommitMessage,
        idempotency_key: IdempotencyKey, branch: Branch | None = None, sha: Sha | None = None,
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "create_or_update_file",
            lambda t: svc.create_or_update_file(t, owner, repo, path, content, message, branch, sha),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={
                "owner": owner, "repo": repo, "path": path, "message": message, "branch": branch, "sha": sha,
                "content_len": len(content), "content_sha": _digest(content),
            },
        )

    # verified=False: never exercised against real GitHub, and it needs the Administration permission, which the App
    # does not have. Not registered unless ENABLE_UNVERIFIED_TOOLS is on.
    @mcp.tool(name="fork_repository", description="Fork a repository to the caller's account or an organization.", annotations=WRITE, verified=False)
    async def fork_repository(
        owner: Owner, repo: Repo, idempotency_key: IdempotencyKey, organization: Owner | None = None
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "fork_repository", lambda t: svc.fork_repository(t, owner, repo, organization),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "organization": organization},
        )


def _digest(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()
