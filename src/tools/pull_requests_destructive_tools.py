"""D-tier pull request tools. Two-step: the first call only returns an approval preview."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from config import Toolset
from github.validators import CommitMessage, IdempotencyKey, Number, Owner, Repo, Sha, Title
from tools.base import DESTRUCTIVE, ToolDeps

TOOLSET = Toolset.PULL_REQUESTS_DESTRUCTIVE

ApprovalId = Annotated[str | None, Field(max_length=128, description="From the approval preview; omit on the first call.")]


def register(d: ToolDeps) -> None:
    svc, rt, mcp = d.services.pull_requests_write, d.runtime, d.mcp

    @mcp.tool(
        name="merge_pull_request",
        description=(
            "DESTRUCTIVE. Merge a pull request. Pass the head sha you reviewed so a later push cannot "
            "slip in. The first call returns an approval preview and changes nothing; repeat with the "
            "approval_id after the user confirms."
        ),
        annotations=DESTRUCTIVE,
    )
    async def merge_pull_request(
        owner: Owner, repo: Repo, number: Number, sha: Sha, idempotency_key: IdempotencyKey,
        merge_method: Literal["merge", "squash", "rebase"] = "squash",
        commit_title: Title | None = None, commit_message: CommitMessage | None = None,
        approval_id: ApprovalId = None,
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "merge_pull_request",
            lambda t: svc.merge_pull_request(t, owner, repo, number, merge_method, commit_title, commit_message, sha),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key, approval_id=approval_id,
            preview=f"Merge PR #{number} in {owner}/{repo} using {merge_method} (head {sha[:7]})",
            arguments={
                "owner": owner, "repo": repo, "number": number, "sha": sha, "merge_method": merge_method,
                "commit_title": commit_title, "commit_message": commit_message,
            },
        )
