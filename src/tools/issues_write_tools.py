from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from config import Toolset
from github.validators import (
    Body,
    Id,
    IdempotencyKey,
    LabelColor,
    LabelName,
    Number,
    Owner,
    Repo,
    Title,
)
from tools.base import WRITE, ToolDeps

TOOLSET = Toolset.ISSUES_WRITE

Labels = Annotated[list[LabelName], Field(max_length=20)]
Assignees = Annotated[list[Annotated[str, Field(min_length=1, max_length=39)]], Field(max_length=10)]


def register(d: ToolDeps) -> None:
    svc, rt, mcp = d.services.issues_write, d.runtime, d.mcp

    @mcp.tool(name="add_issue_comment", description="Comment on an issue or pull request.", annotations=WRITE)
    async def add_issue_comment(
        owner: Owner, repo: Repo, number: Number, body: Body, idempotency_key: IdempotencyKey
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "add_issue_comment", lambda t: svc.add_issue_comment(t, owner, repo, number, body),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "number": number, "body": body},
        )

    @mcp.tool(name="update_issue_comment", description="Edit an existing issue comment.", annotations=WRITE)
    async def update_issue_comment(
        owner: Owner, repo: Repo, comment_id: Id, body: Body, idempotency_key: IdempotencyKey
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "update_issue_comment", lambda t: svc.update_issue_comment(t, owner, repo, comment_id, body),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "comment_id": comment_id, "body": body},
        )

    @mcp.tool(
        name="issue_write",
        description="Create an issue (method=create, title required) or update one (method=update, number required).",
        annotations=WRITE,
    )
    async def issue_write(
        owner: Owner, repo: Repo, method: Literal["create", "update"], idempotency_key: IdempotencyKey,
        number: Number | None = None, title: Title | None = None, body: Body | None = None,
        labels: Labels | None = None, assignees: Assignees | None = None,
        state: Literal["open", "closed"] | None = None,
    ) -> dict[str, Any]:
        from fastmcp.exceptions import ToolError

        if method == "create" and not title:
            raise ToolError("title is required to create an issue.")
        if method == "update" and number is None:
            raise ToolError("number is required to update an issue.")
        fields = {"title": title, "body": body, "labels": labels, "assignees": assignees, "state": state}
        return await rt.run(
            TOOLSET, "issue_write", lambda t: svc.issue_write(t, owner, repo, method, number, fields),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "method": method, "number": number, **fields},
        )

    @mcp.tool(
        name="label_write",
        description="Create or update a label (deleting labels is not supported).",
        annotations=WRITE,
    )
    async def label_write(
        owner: Owner, repo: Repo, method: Literal["create", "update"], name: LabelName, idempotency_key: IdempotencyKey,
        color: LabelColor | None = None, description: Annotated[str | None, Field(max_length=100)] = None,
        new_name: LabelName | None = None,
    ) -> dict[str, Any]:
        fields = {"color": color, "description": description, "new_name": new_name}
        return await rt.run(
            TOOLSET, "label_write", lambda t: svc.label_write(t, owner, repo, method, name, fields),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "method": method, "name": name, **fields},
        )
