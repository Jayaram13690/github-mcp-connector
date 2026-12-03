"""D-tier repository tools. Two-step: the first call only returns an approval preview."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from config import Toolset
from github.validators import Branch, CommitMessage, IdempotencyKey, Owner, Path, Repo, Sha
from tools.base import DESTRUCTIVE, ToolDeps

TOOLSET = Toolset.REPOS_DESTRUCTIVE

ApprovalId = Annotated[str | None, Field(max_length=128, description="From the approval preview; omit on the first call.")]


def register(d: ToolDeps) -> None:
    svc, rt, mcp = d.services.repos_write, d.runtime, d.mcp

    @mcp.tool(
        name="delete_file",
        description=(
            "DESTRUCTIVE. Delete a file with a commit. The first call returns an approval preview and "
            "changes nothing; repeat the call with the approval_id after the user confirms."
        ),
        annotations=DESTRUCTIVE,
    )
    async def delete_file(
        owner: Owner, repo: Repo, path: Path, sha: Sha, message: CommitMessage, idempotency_key: IdempotencyKey,
        branch: Branch | None = None, approval_id: ApprovalId = None,
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "delete_file", lambda t: svc.delete_file(t, owner, repo, path, message, branch, sha),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key, approval_id=approval_id,
            precheck=lambda t: svc.check_branch_writable(t, owner, repo, branch),
            preview=f"Delete {path} from {owner}/{repo}" + (f" on branch {branch}" if branch else "") + f" (blob {sha[:7]})",
            arguments={"owner": owner, "repo": repo, "path": path, "sha": sha, "message": message, "branch": branch},
        )

    @mcp.tool(
        name="create_repository",
        description=(
            "DESTRUCTIVE (creates a new repository). Private by default. The first call returns an "
            "approval preview and changes nothing; repeat with the approval_id after the user confirms."
        ),
        annotations=DESTRUCTIVE,
        verified=False,  # never exercised against real GitHub; not registered unless ENABLE_UNVERIFIED_TOOLS is on
    )
    async def create_repository(
        name: Repo, idempotency_key: IdempotencyKey, org: Owner | None = None,
        description: Annotated[str | None, Field(max_length=350)] = None, private: bool = True,
        approval_id: ApprovalId = None,
    ) -> dict[str, Any]:
        where = org or "the authenticated user's account"
        return await rt.run(
            TOOLSET, "create_repository", lambda t: svc.create_repository(t, name, org, description, private),
            idempotency_key=idempotency_key, approval_id=approval_id,
            preview=f"Create {'private' if private else 'PUBLIC'} repository {name} under {where}",
            arguments={"name": name, "org": org, "description": description, "private": private},
        )
