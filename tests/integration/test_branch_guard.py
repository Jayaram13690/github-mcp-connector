import logging

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from main import create_server
from service.branch_guard import BranchGuard
from tests.conftest import FakeGitHub, FakeTokenSource, make_settings

FLAGS = dict(enable_repos_write=True, enable_repos_destructive=True)
KEY = "key-0123456789"
FILE = {"owner": "o", "repo": "r", "path": "a.md", "content": "hi", "message": "m", "idempotency_key": KEY}
OK_PUT = {"PUT /repos/o/r/contents/a.md": {"content": {"path": "a.md", "sha": "s"}, "commit": {"sha": "c"}}}


def server(api, **settings):
    return create_server(make_settings(**FLAGS, **settings), api=api, token_source=FakeTokenSource())


# ------------------------------------------------------------------ unit
@pytest.mark.parametrize(
    "branch,protected",
    [("main", True), ("master", True), ("feature/x", False), ("main2", False), ("Main", False), ("release/1.0", False)],
)
def test_default_patterns(branch, protected):
    assert BranchGuard(["main", "master"]).is_protected(branch) is protected


def test_glob_patterns_and_off_switch():
    guard = BranchGuard(["release/*", "prod-?"])
    assert guard.is_protected("release/1.0") and guard.is_protected("prod-a")
    assert not guard.is_protected("release") and not guard.is_protected("prod-ab")
    assert not BranchGuard([]).is_protected("main")  # empty list = guard off


def test_settings_defaults_and_validation():
    assert make_settings().protected_branches == ["main", "master"]
    assert make_settings(protected_branches=[]).protected_branches == []
    from config import ConfigError

    with pytest.raises(ConfigError):
        make_settings(protected_branches=["main", " "])


# ----------------------------------------------------------- create_or_update_file
async def test_explicit_protected_branch_refused_and_nothing_sent():
    api = FakeGitHub(OK_PUT)
    async with Client(server(api)) as c:
        with pytest.raises(ToolError, match="protected by connector policy"):
            await c.call_tool("create_or_update_file", {**FILE, "branch": "master"})
    assert api.writes == []


async def test_omitted_branch_resolves_to_default_and_is_refused():
    """The dangerous case: 'forgot to name a branch' must not land on the default branch."""
    api = FakeGitHub({**OK_PUT, "/repos/o/r": {"default_branch": "master"}})
    async with Client(server(api)) as c:
        with pytest.raises(ToolError, match="'master' is protected"):
            await c.call_tool("create_or_update_file", FILE)
    assert api.writes == []


async def test_omitted_branch_allowed_when_default_is_not_protected():
    api = FakeGitHub({**OK_PUT, "/repos/o/r": {"default_branch": "trunk"}})
    async with Client(server(api)) as c:
        await c.call_tool("create_or_update_file", FILE)
    assert len(api.writes) == 1


async def test_feature_branch_allowed():
    api = FakeGitHub(OK_PUT)
    async with Client(server(api)) as c:
        res = await c.call_tool("create_or_update_file", {**FILE, "branch": "feature/test"})
    assert res.data["commit"]["sha"] == "c" and api.writes[0][3]["branch"] == "feature/test"


async def test_custom_patterns_and_disabling():
    api = FakeGitHub(OK_PUT)
    async with Client(server(api, protected_branches=["release/*"])) as c:
        with pytest.raises(ToolError):
            await c.call_tool("create_or_update_file", {**FILE, "branch": "release/2.0"})
        await c.call_tool("create_or_update_file", {**FILE, "branch": "master"})  # no longer protected
    api2 = FakeGitHub(OK_PUT)
    async with Client(server(api2, protected_branches=[])) as c:
        await c.call_tool("create_or_update_file", {**FILE, "branch": "main"})
    assert len(api2.writes) == 1


# ---------------------------------------------------------------- create_branch
async def test_cannot_create_a_branch_named_like_a_protected_one():
    api = FakeGitHub()
    async with Client(server(api)) as c:
        with pytest.raises(ToolError, match="protected"):
            await c.call_tool("create_branch", {"owner": "o", "repo": "r", "branch": "main", "idempotency_key": KEY})
    assert api.writes == [] and api.calls == []


async def test_branching_from_a_protected_branch_is_still_allowed():
    api = FakeGitHub({
        "/repos/o/r/git/ref/heads/master": {"object": {"sha": "abc1234"}},
        "POST /repos/o/r/git/refs": {"object": {"sha": "abc1234"}},
    })
    async with Client(server(api)) as c:
        res = await c.call_tool(
            "create_branch", {"owner": "o", "repo": "r", "branch": "feature/x", "from_branch": "master", "idempotency_key": KEY}
        )
    assert res.data["from"] == "master"


# ------------------------------------------------------------------- delete_file
DELETE = {"owner": "o", "repo": "r", "path": "a.md", "sha": "abcdef1", "message": "rm", "idempotency_key": KEY}


async def test_delete_on_protected_branch_refused_before_any_approval_is_offered():
    api = FakeGitHub()
    async with Client(server(api)) as c:
        with pytest.raises(ToolError, match="protected"):  # at PREVIEW time, not after the user approves
            await c.call_tool("delete_file", {**DELETE, "branch": "main"})
    assert api.writes == []


async def test_delete_on_feature_branch_still_needs_and_accepts_approval():
    api = FakeGitHub({"DELETE /repos/o/r/contents/a.md": {"commit": {"sha": "c1"}}})
    args = {**DELETE, "branch": "cleanup"}
    async with Client(server(api)) as c:
        preview = (await c.call_tool("delete_file", args)).data
        assert preview["approval_required"] is True and api.writes == []
        await c.call_tool("delete_file", {**args, "approval_id": preview["approval_id"]})
    assert len(api.writes) == 1


# ------------------------------------------------------------------------ audit
async def test_denial_is_audited_as_denied_not_error(caplog):
    api = FakeGitHub(OK_PUT)
    with caplog.at_level(logging.INFO, logger="github_mcp.audit"):
        async with Client(server(api)) as c:
            with pytest.raises(ToolError):
                await c.call_tool("create_or_update_file", {**FILE, "branch": "main"})
    rec = [r for r in caplog.records if r.name == "github_mcp.audit"][-1]
    assert rec.outcome == "denied:protected_branch" and rec.tool == "create_or_update_file"


async def test_a_refused_write_is_not_cached_as_success_so_a_corrected_retry_works():
    api = FakeGitHub(OK_PUT)
    async with Client(server(api)) as c:
        with pytest.raises(ToolError):
            await c.call_tool("create_or_update_file", {**FILE, "branch": "main"})
        await c.call_tool("create_or_update_file", {**FILE, "branch": "feature/fixed"})  # same key, other args
    assert len(api.writes) == 1
