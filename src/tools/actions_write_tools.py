from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from config import Toolset
from github.validators import Id, IdempotencyKey, Owner, Ref, Repo, WorkflowId
from tools.base import WRITE, ToolDeps

TOOLSET = Toolset.ACTIONS_WRITE

Inputs = Annotated[dict[str, Annotated[str, Field(max_length=1000)]], Field(max_length=25)]


def register(d: ToolDeps) -> None:
    svc, rt, mcp = d.services.actions_write, d.runtime, d.mcp

    @mcp.tool(
        name="run_workflow",
        description="Trigger a workflow_dispatch workflow on a branch or tag.",
        annotations=WRITE,
    )
    async def run_workflow(
        owner: Owner, repo: Repo, workflow_id: WorkflowId, ref: Ref, idempotency_key: IdempotencyKey,
        inputs: Inputs | None = None,
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "run_workflow", lambda t: svc.run_workflow(t, owner, repo, workflow_id, ref, inputs),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "workflow_id": workflow_id, "ref": ref, "inputs": inputs},
        )

    @mcp.tool(name="rerun_workflow_run", description="Re-run a workflow run.", annotations=WRITE)
    async def rerun_workflow_run(owner: Owner, repo: Repo, run_id: Id, idempotency_key: IdempotencyKey) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "rerun_workflow_run", lambda t: svc.rerun_workflow_run(t, owner, repo, run_id),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "run_id": run_id},
        )

    @mcp.tool(name="cancel_workflow_run", description="Cancel a running workflow run.", annotations=WRITE)
    async def cancel_workflow_run(owner: Owner, repo: Repo, run_id: Id, idempotency_key: IdempotencyKey) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "cancel_workflow_run", lambda t: svc.cancel_workflow_run(t, owner, repo, run_id),
            repo=f"{owner}/{repo}", idempotency_key=idempotency_key,
            arguments={"owner": owner, "repo": repo, "run_id": run_id},
        )
