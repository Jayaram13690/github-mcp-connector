import json
import logging

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from config import Toolset
from main import create_server
from policy import Principal, PrincipalType
from tests.conftest import CANARY_TOKEN, FakeGitHub, FakeTokenSource, make_settings


def server(api=None, tokens=None, settings=None):
    return create_server(settings or make_settings(), api=api or FakeGitHub(), token_source=tokens or FakeTokenSource())


@pytest.mark.parametrize(
    "args",
    [
        {"owner": "o", "repo": "r", "path": "../../etc/passwd"},
        {"owner": "o/../x", "repo": "r", "path": "a"},
        {"owner": "o", "repo": "r?x=1", "path": "a"},
        {"owner": "o", "repo": "r", "path": "/abs"},
    ],
)
async def test_path_injection_rejected_before_any_github_call(args):
    api = FakeGitHub()
    async with Client(server(api=api)) as c:
        with pytest.raises(ToolError):
            await c.call_tool("get_file_contents", args)
    assert api.calls == []


async def test_unknown_arguments_rejected():
    api = FakeGitHub()
    async with Client(server(api=api)) as c:
        with pytest.raises(ToolError):
            await c.call_tool("get_issue", {"owner": "o", "repo": "r", "number": 1, "tenant_id": "other"})
    assert api.calls == []


async def test_tenant_comes_from_identity_not_arguments(caplog):
    api = FakeGitHub({"/user": {"login": "x", "id": 1, "type": "User"}})
    tokens = FakeTokenSource(Principal(PrincipalType.USER, "tenant-A", "alice"))
    with caplog.at_level(logging.INFO, logger="github_mcp.audit"):
        async with Client(server(api=api, tokens=tokens)) as c:
            await c.call_tool("get_me", {})
    rec = next(r for r in caplog.records if r.name == "github_mcp.audit")
    assert rec.tenant == "tenant-A" and rec.actor == "user:alice" and rec.outcome == "ok"


async def test_machine_principal_scoped_to_granted_toolsets_and_repos():
    api = FakeGitHub({"/repos/o/ok/issues/1": {"number": 1, "title": "t", "user": {"login": "a"}, "labels": []}})
    p = Principal(PrincipalType.MACHINE, "t", "m", toolsets=frozenset({Toolset.ISSUES}), repo_allowlist=frozenset({"o/ok"}))
    async with Client(server(api=api, tokens=FakeTokenSource(p))) as c:
        await c.call_tool("get_issue", {"owner": "o", "repo": "ok", "number": 1})
        with pytest.raises(ToolError, match="allowlist"):
            await c.call_tool("get_issue", {"owner": "o", "repo": "other", "number": 1})
        assert "get_me" not in {t.name for t in await c.list_tools()}  # hidden, not just denied
        with pytest.raises(ToolError):
            await c.call_tool("get_me", {})


async def test_token_never_appears_in_logs_or_errors(caplog):
    class Failing(FakeGitHub):
        async def get_json(self, token, path, params=None):
            raise RuntimeError(f"upstream blew up with {token}")

    with caplog.at_level(logging.DEBUG):
        async with Client(server(api=Failing())) as c:
            with pytest.raises(ToolError) as exc:
                await c.call_tool("get_me", {})
    assert CANARY_TOKEN not in str(exc.value)
    from observability.logging import JsonFormatter

    fmt = JsonFormatter()
    assert all(CANARY_TOKEN not in fmt.format(r) for r in caplog.records if r.name.startswith("github_mcp"))


async def test_no_generic_call_any_endpoint_tool():
    async with Client(server()) as c:
        names = {t.name for t in await c.list_tools()}
    forbidden = {"request", "raw_request", "call_api", "graphql", "delete_repository", "merge_pull_request", "push_files"}
    assert not names & forbidden


READ_ONLY_EXCEPTIONS = {"whoami"}  # read-only tools whose names don't start with get/list/search


def test_no_write_verbs_in_registered_tool_names():
    import asyncio

    async def names():
        async with Client(server()) as c:
            return [t.name for t in await c.list_tools()]

    for n in asyncio.run(names()):
        assert n in READ_ONLY_EXCEPTIONS or n.split("_")[0] in {"get", "list", "search"}, n
    assert json  # silence unused import
