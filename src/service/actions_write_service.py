from __future__ import annotations

from typing import Any

from service.base import BaseService


class ActionsWriteService(BaseService):
    async def run_workflow(
        self, token: str, owner: str, repo: str, workflow_id: str, ref: str, inputs: dict[str, str] | None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"ref": ref}
        if inputs:
            body["inputs"] = inputs
        await self._api.send_json(
            token, "POST", f"/repos/{owner}/{repo}/actions/workflows/{workflow_id}/dispatches", body
        )
        return {"status": "dispatched", "workflow": workflow_id, "ref": ref}

    async def rerun_workflow_run(self, token: str, owner: str, repo: str, run_id: int) -> dict[str, Any]:
        await self._api.send_json(token, "POST", f"/repos/{owner}/{repo}/actions/runs/{run_id}/rerun", {})
        return {"status": "rerun_requested", "run_id": run_id}

    async def cancel_workflow_run(self, token: str, owner: str, repo: str, run_id: int) -> dict[str, Any]:
        await self._api.send_json(token, "POST", f"/repos/{owner}/{repo}/actions/runs/{run_id}/cancel", {})
        return {"status": "cancel_requested", "run_id": run_id}
