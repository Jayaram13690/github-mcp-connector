"""Unauthenticated liveness and readiness endpoints. No internal detail is exposed."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from config.version import __version__

log = logging.getLogger("github_mcp.health")

ReadinessCheck = Callable[[], Awaitable[bool]]


def register_health_routes(mcp: FastMCP, readiness_checks: list[ReadinessCheck] | None = None) -> None:
    checks = readiness_checks or []

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        """Liveness: the process is up and serving."""
        return JSONResponse({"status": "ok", "version": __version__}, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/readyz", methods=["GET"])
    async def ready(_: Request) -> JSONResponse:
        """Readiness: dependencies (e.g. Redis) answer. Failures are logged, not returned."""
        for check in checks:
            try:
                ok = await check()
            except Exception:  # noqa: BLE001 - readiness must never raise
                log.warning("readiness check raised", exc_info=True)
                ok = False
            if not ok:
                return JSONResponse({"status": "unavailable"}, status_code=503, headers={"Cache-Control": "no-store"})
        return JSONResponse({"status": "ready"}, headers={"Cache-Control": "no-store"})
