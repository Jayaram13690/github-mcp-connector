"""whoami, and user-only tools hidden from machine clients."""

import json
import logging

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from config import READ_TOOLSETS, Toolset
from main import create_server
from policy import USER_ONLY, Principal, PrincipalType
from tests.conftest import CANARY_TOKEN, FakeGitHub, FakeTokenSource, make_settings

USER_ONLY = {"get_me", "get_teams", "get_team_members"}


def machine(*toolsets, repos=("o/r",)):
    return Principal(
        PrincipalType.MACHINE, "t1", "client:mc_abc123", toolsets=frozenset(toolsets or READ_TOOLSETS),
        repo_allowlist=frozenset(repos), installation_id=42,
    )


def user():
    return Principal(PrincipalType.USER, "t1", "193224489", login="octocat")


def server(principal, api=None):
    return create_server(make_settings(), api=api or FakeGitHub(), token_source=FakeTokenSource(principal))


async def names(mcp):
    async with Client(mcp) as c:
        return {t.name for t in await c.list_tools()}


# ------------------------------------------------------------ user-only tools
async def test_machine_clients_do_not_see_user_only_tools():
    n = await names(server(machine()))
    assert not USER_ONLY & n
    assert "get_file_contents" in n and "whoami" in n  # everything else is untouched


async def test_users_still_see_user_only_tools():
    assert USER_ONLY <= await names(server(user()))


async def test_calling_a_hidden_tool_as_machine_fails_and_reaches_no_github():
    api = FakeGitHub({"/user": {"login": "x", "id": 1, "type": "User"}})
    async with Client(server(machine(), api)) as c:
        with pytest.raises(ToolError):
            await c.call_tool("get_me", {})
    assert api.calls == []


async def test_runtime_refuses_user_only_for_machines_even_if_visibility_were_bypassed(caplog):
    """Defense in depth: the call-time check, independent of the list-time filter."""
    from tools.base import ToolRuntime
    from policy import DefaultPolicyEngine

    runtime = ToolRuntime(FakeTokenSource(machine()), DefaultPolicyEngine(frozenset(Toolset)))
    called = []

    async def call(token):
        called.append(token)
        return {}

    with caplog.at_level(logging.INFO, logger="github_mcp.audit"):
        with pytest.raises(ToolError, match="not available to machine callers"):
            await runtime.run(Toolset.CONTEXT, "get_me", call, callers=USER_ONLY)
    assert called == []
    assert [r.outcome for r in caplog.records if r.name == "github_mcp.audit"] == ["denied:caller_not_supported"]


# ------------------------------------------------------------------- whoami
async def test_whoami_for_machine_describes_scope_and_makes_no_github_call():
    api = FakeGitHub()
    p = machine(Toolset.ISSUES, Toolset.ISSUES_WRITE, Toolset.CONTEXT, repos=("o/r", "o/s"))
    async with Client(create_server(make_settings(enable_issues_write=True), api=api, token_source=FakeTokenSource(p))) as c:
        data = (await c.call_tool("whoami", {})).data
    assert data["type"] == "machine" and data["client_id"] == "mc_abc123"
    assert data["repositories"] == ["o/r", "o/s"] and data["installation_id"] == 42
    assert data["toolsets"] == ["context", "issues", "issues_write"]
    assert api.calls == [] and api.writes == []


async def test_whoami_for_user_returns_login():
    async with Client(server(user())) as c:
        data = (await c.call_tool("whoami", {})).data
    assert data["type"] == "user" and data["login"] == "octocat" and data["github_id"] == "193224489"


async def test_whoami_never_exposes_credentials():
    async with Client(server(machine())) as c:
        text = json.dumps((await c.call_tool("whoami", {})).data)
    assert CANARY_TOKEN not in text and "ghs_" not in text and "ghu_" not in text and "secret" not in text.lower()


async def test_whoami_is_audited_with_the_real_actor(caplog):
    with caplog.at_level(logging.INFO, logger="github_mcp.audit"):
        async with Client(server(machine())) as c:
            await c.call_tool("whoami", {})
    rec = [r for r in caplog.records if r.name == "github_mcp.audit"][-1]
    assert (rec.actor, rec.tool, rec.outcome) == ("machine:client:mc_abc123", "whoami", "ok")


async def test_whoami_requires_authentication():
    tokens = FakeTokenSource(user())
    tokens.authenticated = False
    async with Client(create_server(make_settings(), api=FakeGitHub(), token_source=tokens)) as c:
        with pytest.raises(ToolError, match="Authentication required"):
            await c.call_tool("whoami", {})


async def test_whoami_hidden_when_the_context_toolset_is_not_granted_to_a_machine():
    n = await names(server(machine(Toolset.ISSUES)))
    assert "whoami" not in n  # documented: grant 'context' (part of the default read set) to keep it


def test_principal_from_user_claims_carries_login():
    from fastmcp.server.auth import AccessToken

    from auth import principal_from_access_token

    token = AccessToken(token="x", client_id="c", scopes=[], claims={"sub": "4242", "login": "octocat"})
    p = principal_from_access_token(token, "t")
    assert (p.subject, p.login, p.type) == ("4242", "octocat", PrincipalType.USER)
