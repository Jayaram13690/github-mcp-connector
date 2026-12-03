import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from config import READ_TOOLSETS, Toolset
from main import create_server
from policy import Principal, PrincipalType
from tests.conftest import CANARY_TOKEN, FakeGitHub, FakeTokenSource, make_settings

ALL_ON = dict(
    enable_repos_write=True, enable_issues_write=True, enable_pull_requests_write=True,
    enable_actions_write=True, enable_repos_destructive=True, enable_pull_requests_destructive=True,
    enable_unverified_tools=True,  # fork_repository and create_repository are unregistered without it
)


def server(api=None, tokens=None, **flags):
    return create_server(
        make_settings(**flags), api=api or FakeGitHub(), token_source=tokens or FakeTokenSource()
    )


async def names(mcp):
    async with Client(mcp) as c:
        return {t.name for t in await c.list_tools()}


KEY = "key-0123456789"


# -------------------------------------------------------------- registration
async def test_write_tools_absent_by_default_and_present_when_enabled():
    default = await names(server())
    assert not {"add_issue_comment", "create_branch", "merge_pull_request", "delete_file"} & default
    enabled = await names(server(**ALL_ON))
    assert {
        "create_branch", "create_or_update_file", "fork_repository", "add_issue_comment", "update_issue_comment",
        "issue_write", "label_write", "create_pull_request", "update_pull_request", "update_pull_request_branch",
        "create_pull_request_review", "add_reply_to_pull_request_comment", "run_workflow", "rerun_workflow_run",
        "cancel_workflow_run", "delete_file", "create_repository", "merge_pull_request",
    } <= enabled


async def test_annotations_match_risk_tier():
    async with Client(server(**ALL_ON)) as c:
        tools = {t.name: t for t in await c.list_tools()}
    assert tools["get_me"].annotations.read_only_hint is True
    assert tools["add_issue_comment"].annotations.read_only_hint is False
    assert tools["add_issue_comment"].annotations.destructive_hint is False
    for name in ("merge_pull_request", "delete_file", "create_repository"):
        assert tools[name].annotations.destructive_hint is True, name


async def test_no_delete_repository_tool_exists():
    assert "delete_repository" not in await names(server(**ALL_ON))


async def test_every_write_tool_requires_an_idempotency_key():
    async with Client(server(**ALL_ON)) as c:
        for t in await c.list_tools():
            if t.annotations.read_only_hint is False:
                assert "idempotency_key" in t.input_schema["required"], t.name


# ---------------------------------------------------------------- W tier
async def test_issue_comment_is_sent_with_callers_token_and_trimmed():
    api = FakeGitHub({"POST /repos/o/r/issues/5/comments": {"id": 9, "html_url": "u", "created_at": "t", "user": {"login": "x"}}})
    async with Client(server(api=api, **ALL_ON)) as c:
        res = await c.call_tool(
            "add_issue_comment", {"owner": "o", "repo": "r", "number": 5, "body": "hi", "idempotency_key": KEY}
        )
    assert res.data == {"id": 9, "html_url": "u", "created_at": "t"}
    token, method, path, body = api.writes[0]
    assert (token, method, path, body) == (CANARY_TOKEN, "POST", "/repos/o/r/issues/5/comments", {"body": "hi"})


async def test_idempotent_replay_does_not_repeat_the_write():
    api = FakeGitHub({"POST /repos/o/r/issues/5/comments": {"id": 9, "html_url": "u", "created_at": "t"}})
    args = {"owner": "o", "repo": "r", "number": 5, "body": "hi", "idempotency_key": KEY}
    async with Client(server(api=api, **ALL_ON)) as c:
        first = await c.call_tool("add_issue_comment", args)
        again = await c.call_tool("add_issue_comment", args)
    assert len(api.writes) == 1
    assert again.data["idempotent_replay"] is True and again.data["id"] == first.data["id"]


async def test_idempotency_key_reuse_with_different_arguments_conflicts():
    api = FakeGitHub({"POST /repos/o/r/issues/5/comments": {"id": 9}})
    async with Client(server(api=api, **ALL_ON)) as c:
        await c.call_tool("add_issue_comment", {"owner": "o", "repo": "r", "number": 5, "body": "a", "idempotency_key": KEY})
        with pytest.raises(ToolError, match="idempotency key"):
            await c.call_tool("add_issue_comment", {"owner": "o", "repo": "r", "number": 5, "body": "DIFFERENT", "idempotency_key": KEY})
    assert len(api.writes) == 1


async def test_failed_write_is_not_cached_so_retry_can_succeed():
    from github.errors import GitHubUnavailable

    class Flaky(FakeGitHub):
        calls_made = 0

        async def send_json(self, token, method, path, body=None):
            Flaky.calls_made += 1
            if Flaky.calls_made == 1:
                raise GitHubUnavailable("GitHub is temporarily unavailable.", 503)
            return {"id": 1}

    args = {"owner": "o", "repo": "r", "number": 1, "body": "x", "idempotency_key": KEY}
    async with Client(server(api=Flaky(), **ALL_ON)) as c:
        with pytest.raises(ToolError, match="temporarily"):
            await c.call_tool("add_issue_comment", args)
        assert (await c.call_tool("add_issue_comment", args)).data["id"] == 1


async def test_issue_write_validates_method_requirements():
    async with Client(server(**ALL_ON)) as c:
        with pytest.raises(ToolError, match="title"):
            await c.call_tool("issue_write", {"owner": "o", "repo": "r", "method": "create", "idempotency_key": KEY})
        with pytest.raises(ToolError, match="number"):
            await c.call_tool("issue_write", {"owner": "o", "repo": "r", "method": "update", "idempotency_key": KEY})


async def test_create_or_update_file_encodes_content_and_enforces_size():
    import base64

    api = FakeGitHub({"PUT /repos/o/r/contents/docs/a.md": {"content": {"path": "docs/a.md", "sha": "s"}, "commit": {"sha": "c"}}})
    args = {"owner": "o", "repo": "r", "path": "docs/a.md", "content": "héllo", "message": "add", "branch": "feat", "idempotency_key": KEY}
    async with Client(server(api=api, **ALL_ON)) as c:
        res = await c.call_tool("create_or_update_file", args)
        assert res.data["commit"]["sha"] == "c"
        body = api.writes[0][3]
        assert base64.b64decode(body["content"]).decode() == "héllo" and body["branch"] == "feat"
        with pytest.raises(ToolError):
            await c.call_tool("create_or_update_file", {**args, "path": "../x", "idempotency_key": "other-key-123"})
    big = server(api=FakeGitHub(), **{**ALL_ON, "max_file_bytes": 1000})
    async with Client(big) as c:
        with pytest.raises(ToolError, match="limit"):
            await c.call_tool("create_or_update_file", {**args, "content": "x" * 2000, "idempotency_key": "big-key-12345"})


async def test_create_branch_resolves_default_branch_then_creates_ref():
    api = FakeGitHub({
        "/repos/o/r": {"default_branch": "main"},
        "/repos/o/r/git/ref/heads/main": {"object": {"sha": "abc123"}},
        "POST /repos/o/r/git/refs": {"object": {"sha": "abc123"}},
    })
    async with Client(server(api=api, **ALL_ON)) as c:
        res = await c.call_tool("create_branch", {"owner": "o", "repo": "r", "branch": "feat/x", "idempotency_key": KEY})
    assert res.data == {"branch": "feat/x", "from": "main", "sha": "abc123"}
    assert api.writes[0][3] == {"ref": "refs/heads/feat/x", "sha": "abc123"}


async def test_write_toolset_disabled_individually():
    n = await names(server(enable_issues_write=True))
    assert "add_issue_comment" in n and "create_branch" not in n


# ---------------------------------------------------------------- D tier
MERGE = {"owner": "o", "repo": "r", "number": 3, "sha": "abcdef1234", "idempotency_key": KEY}


async def test_destructive_first_call_only_previews():
    api = FakeGitHub()
    async with Client(server(api=api, **ALL_ON)) as c:
        res = await c.call_tool("merge_pull_request", MERGE)
    assert res.data["approval_required"] is True and res.data["approval_id"]
    assert "Merge PR #3" in res.data["action"]
    assert api.writes == []  # nothing happened


async def test_destructive_executes_only_with_matching_single_use_approval():
    api = FakeGitHub({"PUT /repos/o/r/pulls/3/merge": {"merged": True, "sha": "m1", "message": "ok"}})
    async with Client(server(api=api, **ALL_ON)) as c:
        approval = (await c.call_tool("merge_pull_request", MERGE)).data["approval_id"]
        done = await c.call_tool("merge_pull_request", {**MERGE, "approval_id": approval})
        assert done.data["merged"] is True and len(api.writes) == 1
        assert api.writes[0][3]["sha"] == "abcdef1234"

        # approval is single use: a new idempotency key + same approval fails
        with pytest.raises(ToolError, match="Approval"):
            await c.call_tool("merge_pull_request", {**MERGE, "idempotency_key": "another-key-1", "approval_id": approval})
    assert len(api.writes) == 1


async def test_approval_bound_to_arguments():
    api = FakeGitHub({"PUT /repos/o/r/pulls/3/merge": {"merged": True}})
    async with Client(server(api=api, **ALL_ON)) as c:
        approval = (await c.call_tool("merge_pull_request", MERGE)).data["approval_id"]
        with pytest.raises(ToolError, match="Approval"):
            await c.call_tool("merge_pull_request", {**MERGE, "number": 4, "approval_id": approval})  # different PR
    assert api.writes == []


async def test_approval_bound_to_caller_and_tool():
    api = FakeGitHub({"PUT /repos/o/r/pulls/3/merge": {"merged": True}})
    alice, bob = FakeTokenSource(Principal(PrincipalType.USER, "t", "alice")), FakeTokenSource(Principal(PrincipalType.USER, "t", "bob"))
    mcp = server(api=api, tokens=alice, **ALL_ON)
    async with Client(mcp) as c:
        approval = (await c.call_tool("merge_pull_request", MERGE)).data["approval_id"]
        alice.principal_value = bob.principal_value  # a different user replays alice's approval
        with pytest.raises(ToolError, match="Approval"):
            await c.call_tool("merge_pull_request", {**MERGE, "approval_id": approval})
    assert api.writes == []


async def test_approval_expires(monkeypatch):
    import time

    api = FakeGitHub({"PUT /repos/o/r/pulls/3/merge": {"merged": True}})
    async with Client(server(api=api, approval_ttl_seconds=30, **ALL_ON)) as c:
        approval = (await c.call_tool("merge_pull_request", MERGE)).data["approval_id"]
        real = time.time
        monkeypatch.setattr(time, "time", lambda: real() + 120)
        with pytest.raises(ToolError, match="Approval"):
            await c.call_tool("merge_pull_request", {**MERGE, "approval_id": approval})
    assert api.writes == []


async def test_replay_after_success_does_not_need_a_new_approval():
    api = FakeGitHub({"PUT /repos/o/r/pulls/3/merge": {"merged": True, "sha": "m"}})
    async with Client(server(api=api, **ALL_ON)) as c:
        approval = (await c.call_tool("merge_pull_request", MERGE)).data["approval_id"]
        await c.call_tool("merge_pull_request", {**MERGE, "approval_id": approval})
        again = await c.call_tool("merge_pull_request", {**MERGE, "approval_id": approval})
    assert again.data["idempotent_replay"] is True and len(api.writes) == 1


async def test_delete_file_and_create_repository_use_the_approval_flow():
    api = FakeGitHub({
        "DELETE /repos/o/r/contents/a.txt": {"commit": {"sha": "c1"}},
        "POST /orgs/org/repos": {"full_name": "org/new", "private": True},
    })
    del_args = {"owner": "o", "repo": "r", "path": "a.txt", "sha": "abcdef1", "message": "rm", "branch": "cleanup", "idempotency_key": KEY}
    repo_args = {"name": "new", "org": "org", "idempotency_key": "repo-key-12345"}
    async with Client(server(api=api, **ALL_ON)) as c:
        for tool, args in (("delete_file", del_args), ("create_repository", repo_args)):
            preview = (await c.call_tool(tool, args)).data
            assert preview["approval_required"] is True
            await c.call_tool(tool, {**args, "approval_id": preview["approval_id"]})
    assert [w[1:3] for w in api.writes] == [("DELETE", "/repos/o/r/contents/a.txt"), ("POST", "/orgs/org/repos")]
    assert api.writes[1][3]["private"] is True  # private by default


# --------------------------------------------------------- machine principals
def machine(*toolsets, repos=("o/r",)):
    return Principal(
        PrincipalType.MACHINE, "t", "client:mc_1",
        toolsets=frozenset(toolsets), repo_allowlist=frozenset(repos), installation_id=1,
    )


async def test_machine_without_write_grant_cannot_see_or_call_write_tools():
    tokens = FakeTokenSource(machine(*READ_TOOLSETS))
    api = FakeGitHub()
    mcp = server(api=api, tokens=tokens, **ALL_ON)
    n = await names(mcp)
    assert "get_issue" in n and not {"add_issue_comment", "merge_pull_request", "create_branch"} & n
    async with Client(mcp) as c:
        with pytest.raises(ToolError):
            await c.call_tool("add_issue_comment", {"owner": "o", "repo": "r", "number": 1, "body": "x", "idempotency_key": KEY})
    assert api.writes == []


async def test_machine_with_grant_can_write_only_inside_allowlist_and_never_destructive():
    tokens = FakeTokenSource(machine(*READ_TOOLSETS, Toolset.ISSUES_WRITE, Toolset.PULL_REQUESTS_DESTRUCTIVE))
    api = FakeGitHub({"POST /repos/o/r/issues/1/comments": {"id": 1}})
    mcp = server(api=api, tokens=tokens, **ALL_ON)
    n = await names(mcp)
    assert "add_issue_comment" in n
    assert "merge_pull_request" not in n  # destructive hidden even if (wrongly) granted
    async with Client(mcp) as c:
        await c.call_tool("add_issue_comment", {"owner": "o", "repo": "r", "number": 1, "body": "x", "idempotency_key": KEY})
        with pytest.raises(ToolError, match="allowlist"):
            await c.call_tool("add_issue_comment", {"owner": "o", "repo": "other", "number": 1, "body": "x", "idempotency_key": "key-9999999"})
    assert len(api.writes) == 1


async def test_audit_records_write_outcomes(caplog):
    import logging

    api = FakeGitHub({"POST /repos/o/r/issues/1/comments": {"id": 1}})
    args = {"owner": "o", "repo": "r", "number": 1, "body": "secret body text", "idempotency_key": KEY}
    with caplog.at_level(logging.INFO, logger="github_mcp.audit"):
        async with Client(server(api=api, **ALL_ON)) as c:
            await c.call_tool("add_issue_comment", args)
            await c.call_tool("add_issue_comment", args)
    recs = [r for r in caplog.records if r.name == "github_mcp.audit"]
    assert [r.outcome for r in recs] == ["ok", "replay"]
    assert all(r.risk == "W" and r.tool == "add_issue_comment" for r in recs)
    assert all("secret body text" not in str(r.__dict__) for r in recs)  # hash only, never content


# ---------------------------------------------------- real-world GitHub ids
BIG = 12_345_678_901  # Actions run/job ids and comment ids exceed 10 billion / 2 billion in practice


@pytest.mark.parametrize(
    "tool,args,key",
    [
        ("get_workflow_run", {"run_id": BIG}, "/repos/o/r/actions/runs/12345678901"),
        ("list_workflow_jobs", {"run_id": BIG}, "/repos/o/r/actions/runs/12345678901/jobs"),
        ("get_job_logs", {"job_id": BIG}, "/repos/o/r/actions/jobs/12345678901/logs"),
    ],
)
async def test_read_tools_accept_eleven_digit_ids(tool, args, key):
    api = FakeGitHub({key: {"workflow_runs": [], "jobs": [], "id": BIG} if "logs" not in key else "log text"})
    async with Client(server(api=api)) as c:
        await c.call_tool(tool, {"owner": "o", "repo": "r", **args})
    assert api.calls[0][1] == key


@pytest.mark.parametrize(
    "tool,args,method,path",
    [
        ("rerun_workflow_run", {"run_id": BIG}, "POST", "/repos/o/r/actions/runs/12345678901/rerun"),
        ("cancel_workflow_run", {"run_id": BIG}, "POST", "/repos/o/r/actions/runs/12345678901/cancel"),
        ("update_issue_comment", {"comment_id": BIG, "body": "x"}, "PATCH", "/repos/o/r/issues/comments/12345678901"),
        ("add_reply_to_pull_request_comment", {"number": 1, "comment_id": BIG, "body": "x"}, "POST",
         "/repos/o/r/pulls/1/comments/12345678901/replies"),
    ],
)
async def test_write_tools_accept_eleven_digit_ids(tool, args, method, path):
    api = FakeGitHub()
    async with Client(server(api=api, **ALL_ON)) as c:
        await c.call_tool(tool, {"owner": "o", "repo": "r", "idempotency_key": KEY, **args})
    assert api.writes[0][1:3] == (method, path)


async def test_issue_and_pr_numbers_stay_bounded():
    async with Client(server()) as c:
        with pytest.raises(ToolError):
            await c.call_tool("get_issue", {"owner": "o", "repo": "r", "number": 10**12})


# ------------------------------------------------------- unverified tools flag
UNVERIFIED = {"fork_repository", "create_repository"}
ALL_ON_VERIFIED_ONLY = {k: v for k, v in ALL_ON.items() if k != "enable_unverified_tools"}


async def test_unverified_tools_are_not_registered_even_when_their_toolsets_are_on():
    n = await names(server(**ALL_ON_VERIFIED_ONLY))
    assert not UNVERIFIED & n
    assert {"create_branch", "delete_file", "merge_pull_request"} <= n  # their siblings in the same toolsets remain


async def test_unverified_tools_appear_only_with_the_explicit_flag():
    assert UNVERIFIED <= await names(server(**ALL_ON))


async def test_unverified_tool_cannot_be_called_when_off():
    async with Client(server(**ALL_ON_VERIFIED_ONLY)) as c:
        with pytest.raises(ToolError):
            await c.call_tool("create_repository", {"name": "x", "idempotency_key": KEY})


def test_unverified_flag_defaults_off():
    assert make_settings().enable_unverified_tools is False


# ------------------------------------------------- review body rule and inline comments
REVIEW = {"owner": "o", "repo": "r", "number": 3, "idempotency_key": KEY}


@pytest.mark.parametrize("event", ["COMMENT", "REQUEST_CHANGES"])
async def test_review_requires_body_for_comment_and_request_changes(event):
    api = FakeGitHub()
    async with Client(server(api=api, **ALL_ON)) as c:
        with pytest.raises(ToolError, match="body is required"):
            await c.call_tool("create_pull_request_review", {**REVIEW, "event": event})
    assert api.writes == []


async def test_review_approve_needs_no_body_and_sends_inline_comments():
    api = FakeGitHub({"POST /repos/o/r/pulls/3/reviews": {"id": 9, "state": "APPROVED"}})
    comments = [{"path": "a.py", "body": "nit", "line": 4, "side": "RIGHT"}]
    async with Client(server(api=api, **ALL_ON)) as c:
        await c.call_tool("create_pull_request_review", {**REVIEW, "event": "APPROVE", "comments": comments})
    sent = api.writes[0][3]
    assert sent == {"event": "APPROVE", "comments": comments}


async def test_review_inline_comment_validation():
    api = FakeGitHub()
    bad = [{"path": "a.py", "body": "x", "line": 3, "start_line": 5}]
    async with Client(server(api=api, **ALL_ON)) as c:
        with pytest.raises(ToolError):
            await c.call_tool("create_pull_request_review", {**REVIEW, "event": "APPROVE", "comments": bad})
        with pytest.raises(ToolError):
            await c.call_tool("create_pull_request_review", {
                **REVIEW, "event": "APPROVE", "comments": [{"path": "../x", "body": "x", "line": 1}]})
    assert api.writes == []
