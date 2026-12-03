from __future__ import annotations

from typing import Any

import pytest
from cryptography.fernet import Fernet

from auth.token_source import AuthenticationError, CallerContext
from config import Settings, load_settings
from policy import Principal, PrincipalType

CANARY_TOKEN = "ghu_CANARYSECRET0123456789abcdefghijkl"


def make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "public_base_url": "http://localhost:8000",
        "github_app_client_id": "client-id",
        "github_app_client_secret": "client-secret",
        "jwt_signing_key": "k" * 40,
        "storage_fernet_key": Fernet.generate_key().decode(),
    }
    base.update(overrides)
    return load_settings(**base)


class FakeTokenSource:
    def __init__(self, principal: Principal | None = None, token: str = CANARY_TOKEN) -> None:
        self.principal_value = principal or Principal(PrincipalType.USER, "default", "octocat")
        self.token = token
        self.authenticated = True

    def principal(self) -> Principal:
        if not self.authenticated:
            raise AuthenticationError("authentication required")
        return self.principal_value

    async def current(self) -> CallerContext:
        return CallerContext(self.principal(), self.token)


class FakeGitHub:
    """Records calls and serves canned responses by path."""

    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []
        self.writes: list[tuple[str, str, str, dict[str, Any] | None]] = []

    async def get_json(self, token: str, path: str, params: dict[str, Any] | None = None) -> Any:
        self.calls.append((token, path, params))
        return self.responses[path]

    async def get_text(self, token: str, path: str, params: dict[str, Any] | None = None) -> str:
        self.calls.append((token, path, params))
        return self.responses[path]

    async def send_json(self, token: str, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        self.writes.append((token, method, path, body))
        return self.responses.get(f"{method} {path}", {})


@pytest.fixture
def settings() -> Settings:
    return make_settings()
