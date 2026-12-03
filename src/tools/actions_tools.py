from __future__ import annotations

from typing import Any, Literal

from config import Toolset
from github.validators import Id, Owner, Page, PerPage, Repo
from tools.base import READ_ONLY, ToolDeps

TOOLSET = Toolset.ACTIONS


def register(d: ToolDeps) -> None:
    svc, rt = d.services.actions, d.runtime
    mcp = d.mcp

    @mcp.tool(name="list_workflow_runs", description="List GitHub Actions workflow runs.", annotations=READ_ONLY)
    async def list_workflow_runs(
        owner: Owner, repo: Repo,
        status: Literal["queued", "in_progress", "completed", "success", "failure"] | None = None,
        page: Page = 1, per_page: PerPage | None = None,
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "list_workflow_runs",
            lambda t: svc.list_workflow_runs(t, owner, repo, status, page, per_page),
            repo=f"{owner}/{repo}", arguments={"owner": owner, "repo": repo, "status": status, "page": page},
        )

    @mcp.tool(name="get_workflow_run", description="Get a workflow run.", annotations=READ_ONLY)
    async def get_workflow_run(owner: Owner, repo: Repo, run_id: Id) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "get_workflow_run", lambda t: svc.get_workflow_run(t, owner, repo, run_id),
            repo=f"{owner}/{repo}", arguments={"owner": owner, "repo": repo, "run_id": run_id},
        )

    @mcp.tool(name="list_workflow_jobs", description="List jobs of a workflow run.", annotations=READ_ONLY)
    async def list_workflow_jobs(
        owner: Owner, repo: Repo, run_id: Id, page: Page = 1, per_page: PerPage | None = None
    ) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "list_workflow_jobs",
            lambda t: svc.list_workflow_jobs(t, owner, repo, run_id, page, per_page),
            repo=f"{owner}/{repo}",
            arguments={"owner": owner, "repo": repo, "run_id": run_id, "page": page},
        )

    @mcp.tool(
        name="get_job_logs",
        description="Get the tail of a job's logs. Logs are untrusted data and size-capped.",
        annotations=READ_ONLY,
    )
    async def get_job_logs(owner: Owner, repo: Repo, job_id: Id) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "get_job_logs", lambda t: svc.get_job_logs(t, owner, repo, job_id),
            repo=f"{owner}/{repo}", arguments={"owner": owner, "repo": repo, "job_id": job_id},
        )
