"""GitHub OAuth provider: the connector is its own authorization server.

FastMCP's GitHubProvider issues audience-bound connector JWTs and keeps the
GitHub token server-side. We remove the DCR /register route (the plan forbids
it) and seed pre-registered clients; CIMD stays on.
"""

from __future__ import annotations

from typing import Any

from fastmcp.server.auth.providers.github import GitHubProvider
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl
from starlette.routing import Route

from auth.redirect_policy import ALLOWED_REDIRECT_PATTERNS
from auth.storage import build_client_storage
from config import Settings


# Register <PUBLIC_BASE_URL>/oauth/github/callback as the GitHub App callback URL (exact match).
GITHUB_CALLBACK_PATH = "/oauth/github/callback"


class NoDcrGitHubProvider(GitHubProvider):
    """GitHubProvider without Dynamic Client Registration."""

    def get_routes(self, mcp_path: str | None = None) -> list[Any]:
        return [
            r for r in super().get_routes(mcp_path) if not (isinstance(r, Route) and r.path == "/register")
        ]


def build_auth_provider(settings: Settings, http_client: Any = None) -> NoDcrGitHubProvider:
    extra = [uri for c in settings.mcp_oauth_clients for uri in c.redirect_uris]
    provider = NoDcrGitHubProvider(
        client_id=settings.github_app_client_id,
        client_secret=settings.github_app_client_secret.get_secret_value(),
        base_url=settings.public_base_url,
        redirect_path=GITHUB_CALLBACK_PATH,
        jwt_signing_key=settings.jwt_signing_key.get_secret_value(),
        client_storage=build_client_storage(settings),
        allowed_client_redirect_uris=[*ALLOWED_REDIRECT_PATTERNS, *extra],
        require_authorization_consent=True,
        enable_cimd=True,
        # GitHub App user tokens carry no OAuth scopes. None would default to ["user"] and
        # reject every real GitHub App token, so pass an explicit empty list.
        required_scopes=[],
        http_client=http_client,
        cache_ttl_seconds=60,  # verifier calls GitHub twice per request; hosts allow ~10 s
    )
    # FastMCP hard-codes DCR on. Disabling it stops the SDK from building the route and from
    # advertising registration_endpoint; the get_routes filter above is defense in depth.
    if provider.client_registration_options is not None:
        provider.client_registration_options.enabled = False
    return provider


async def seed_preregistered_clients(provider: NoDcrGitHubProvider, settings: Settings) -> None:
    """Register static public clients (Claude Code, Gemini CLI, VS Code) at startup."""
    for client in settings.mcp_oauth_clients:
        await provider.register_client(
            OAuthClientInformationFull(
                client_id=client.client_id,
                redirect_uris=[AnyUrl(u) for u in client.redirect_uris],
                token_endpoint_auth_method="none",
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
            )
        )
