from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from config import Toolset
from fastmcp.exceptions import ToolError

from github.validators import Body, Branch, Id, IdempotencyKey, Number, Owner, Repo, ReviewComment, Title
from tools.base import WRITE, ToolDeps

TOOLSET = Toolset.PULL_REQUESTS_WRITE


def register(d: ToolDeps) -> None:
    svc, rt, mcp = d.services.pull_requests_write, d.runtime, d.mcp

    @mcp.tool(name="create_pull_request", description="Open a pull request.", annotations=WRITE)
    async def create_pull_request(
        owner: Owner, repo: Repo, title: Title, head: Branch, base: Branch, idempotency_key: IdempotencyKey,
        body: Body | None = None, draft: bool = False,
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "create_pull_request",
            lambda t: svc.create_pull_request(t, owner, repo, title, head, base, body, draft),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "title": title, "head": head, "base": base, "body": body, "draft": draft},
        )

    @mcp.tool(
        name="update_pull_request",
        description="Update a pull request's title, body, base branch or open/closed state (not merge).",
        annotations=WRITE,
    )
    async def update_pull_request(
        owner: Owner, repo: Repo, number: Number, idempotency_key: IdempotencyKey,
        title: Title | None = None, body: Body | None = None, base: Branch | None = None,
        state: Literal["open", "closed"] | None = None,
    ) -> dict[str, Any]:
        fields = {"title": title, "body": body, "base": base, "state": state}
        return await rt.run(
            TOOLSET, "update_pull_request", lambda t: svc.update_pull_request(t, owner, repo, number, fields),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "number": number, **fields},
        )

    @mcp.tool(
        name="update_pull_request_branch",
        description="Merge the base branch into the pull request's head branch.",
        annotations=WRITE,
    )
    async def update_pull_request_branch(
        owner: Owner, repo: Repo, number: Number, idempotency_key: IdempotencyKey
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "update_pull_request_branch", lambda t: svc.update_pull_request_branch(t, owner, repo, number),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "number": number},
        )

    @mcp.tool(
        name="create_pull_request_review",
        description=(
            "Submit a review: COMMENT, APPROVE or REQUEST_CHANGES. A body is required for COMMENT and REQUEST_CHANGES. "
            "Optional inline comments (path, body, line) attach to lines of the diff."
        ),
        annotations=WRITE,
    )
    async def create_pull_request_review(
        owner: Owner, repo: Repo, number: Number, event: Literal["COMMENT", "APPROVE", "REQUEST_CHANGES"],
        idempotency_key: IdempotencyKey, body: Body | None = None,
        comments: Annotated[list[ReviewComment], Field(max_length=50)] | None = None,
    ) -> dict[str, Any]:
        if event in ("COMMENT", "REQUEST_CHANGES") and not body:
            raise ToolError(f"A body is required when the review event is {event}.")
        inline = [c.model_dump(exclude_none=True) for c in comments or []]
        return await rt.run(
            TOOLSET, "create_pull_request_review",
            lambda t: svc.create_pull_request_review(t, owner, repo, number, event, body, inline),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "number": number, "event": event, "body": body, "comments": inline},
        )

    @mcp.tool(
        name="add_reply_to_pull_request_comment",
        description="Reply to a pull request review comment.",
        annotations=WRITE,
    )
    async def add_reply_to_pull_request_comment(
        owner: Owner, repo: Repo, number: Number, comment_id: Id, body: Body, idempotency_key: IdempotencyKey
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "add_reply_to_pull_request_comment",
            lambda t: svc.add_reply_to_pull_request_comment(t, owner, repo, number, comment_id, body),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "number": number, "comment_id": comment_id, "body": body},
        )
