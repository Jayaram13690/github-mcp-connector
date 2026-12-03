import json
import logging

import httpx
import pytest
import respx
from fastmcp import Client

from main import create_server
from observability.logging import JsonFormatter, request_id_var
from tests.conftest import CANARY_TOKEN, FakeTokenSource, make_settings

API = "https://api.github.com"
ISSUE = {"number": 1, "title": "t", "state": "open", "user": {"login": "a"}, "labels": [], "body": "BODY-SECRET"}


def calls(caplog):
    return [r for r in caplog.records if r.name == "github_mcp.github_calls"]


async def run_get_issue(settings):
    mcp = create_server(settings, token_source=FakeTokenSource())  # real HttpxGitHubClient, mocked transport
    async with Client(mcp) as c:
        await c.call_tool("get_issue", {"owner": "o", "repo": "r", "number": 1})


@respx.mock
async def test_disabled_by_default_logs_nothing(caplog):
    respx.get(f"{API}/repos/o/r/issues/1").mock(return_value=httpx.Response(200, json=ISSUE))
    with caplog.at_level(logging.INFO):
        await run_get_issue(make_settings())
    assert calls(caplog) == []


@respx.mock
async def test_enabled_logs_method_path_status_and_permission_header(caplog):
    respx.get(f"{API}/repos/o/r/issues/1").mock(
        return_value=httpx.Response(200, json=ISSUE, headers={"x-accepted-github-permissions": "issues=read; pull_requests=read"})
    )
    with caplog.at_level(logging.INFO):
        await run_get_issue(make_settings(log_github_calls=True))
    [rec] = calls(caplog)
    assert (rec.method, rec.path, rec.status) == ("GET", "/repos/o/r/issues/1", 200)
    assert rec.accepted_permissions == "issues=read; pull_requests=read"


@respx.mock
async def test_logs_failures_too_because_403_and_404_are_the_interesting_ones(caplog):
    respx.get(f"{API}/repos/o/r/issues/1").mock(
        return_value=httpx.Response(403, json={"message": "x"}, headers={"x-accepted-github-permissions": "issues=read"})
    )
    with caplog.at_level(logging.INFO):
        with pytest.raises(Exception):
            await run_get_issue(make_settings(log_github_calls=True, github_max_retries=0))
    [rec] = calls(caplog)
    assert rec.status == 403 and rec.accepted_permissions == "issues=read"


@respx.mock
async def test_never_logs_tokens_bodies_or_query_strings(caplog):
    respx.get(f"{API}/repos/o/r/issues").mock(return_value=httpx.Response(200, json=[ISSUE], headers={"x-github-request-id": "ABC"}))
    mcp = create_server(make_settings(log_github_calls=True), token_source=FakeTokenSource())
    with caplog.at_level(logging.DEBUG):
        async with Client(mcp) as c:
            await c.call_tool("list_issues", {"owner": "o", "repo": "r", "state": "all"})
    text = " ".join(JsonFormatter().format(r) for r in calls(caplog))
    assert CANARY_TOKEN not in text and "BODY-SECRET" not in text
    assert "state=all" not in text and "per_page" not in text and "?" not in text  # bare path only


@respx.mock
async def test_log_line_carries_the_request_id_for_correlation_with_the_audit_line():
    """Lines are formatted at emit time, inside the request context, exactly as in production."""
    respx.get(f"{API}/repos/o/r/issues/1").mock(return_value=httpx.Response(200, json=ISSUE))
    emitted: list[dict] = []

    class Capture(logging.Handler):
        def emit(self, record):
            emitted.append(json.loads(JsonFormatter().format(record)))

    handler, root = Capture(level=logging.INFO), logging.getLogger()
    root.addHandler(handler)
    old_level, token = root.level, request_id_var.set("req-correlate-1")
    root.setLevel(logging.INFO)
    try:
        await run_get_issue(make_settings(log_github_calls=True))
    finally:
        request_id_var.reset(token)
        root.removeHandler(handler)
        root.setLevel(old_level)
    call = next(e for e in emitted if e["logger"] == "github_mcp.github_calls")
    audit = next(e for e in emitted if e["logger"] == "github_mcp.audit")
    assert call["request_id"] == audit["request_id"] == "req-correlate-1"
    assert call["path"] == "/repos/o/r/issues/1" and audit["tool"] == "get_issue"
