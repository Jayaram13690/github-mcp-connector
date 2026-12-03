from __future__ import annotations

from typing import Any

from github import dto
from service.base import BaseService


class ActionsService(BaseService):
    async def list_workflow_runs(
        self, token: str, owner: str, repo: str, status: str | None, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token, f"/repos/{owner}/{repo}/actions/runs", self._params(page, per_page, status=status)
        )
        return self._page(data.get("workflow_runs", []), dto.RUN, page, self._size(per_page))

    async def get_workflow_run(self, token: str, owner: str, repo: str, run_id: int) -> dict[str, Any]:
        data = await self._api.get_json(token, f"/repos/{owner}/{repo}/actions/runs/{run_id}")
        return dto.project(data, dto.RUN)

    async def list_workflow_jobs(
        self, token: str, owner: str, repo: str, run_id: int, page: int, per_page: int | None
    ) -> dict[str, Any]:
        data = await self._api.get_json(
            token, f"/repos/{owner}/{repo}/actions/runs/{run_id}/jobs", self._params(page, per_page)
        )
        return self._page(data.get("jobs", []), dto.JOB, page, self._size(per_page))

    async def get_job_logs(self, token: str, owner: str, repo: str, job_id: int) -> dict[str, Any]:
        text = await self._api.get_text(token, f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs")
        limit = self._settings.max_response_chars
        tail = text[-limit:] if len(text) > limit else text  # failures are usually at the end
        return {"job_id": job_id, "logs": dto.untrusted_text(tail, limit) | {"truncated": len(text) > limit}}
