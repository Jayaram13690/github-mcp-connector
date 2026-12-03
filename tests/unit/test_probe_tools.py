import re
from pathlib import Path

import pytest

from config import TOOLSET_RISK, Toolset
from scripts.probe_tools import _tool_toolsets, classify, decisive, fmt_permissions, required_permission


@pytest.mark.parametrize(
    "statuses,ok,policy,expected",
    [
        ([], True, False, "ok"),
        ([403], False, False, "denied"),
        ([404], False, False, "not_found"),
        ([422], False, False, "precondition"),
        ([409], False, False, "precondition"),
        ([405], False, False, "precondition"),
        ([429], False, False, "rate_limited"),
        ([500], False, False, "error"),
        ([], False, True, "policy_denied"),
        ([], False, False, "error"),
        ([200, 404], False, False, "not_found"),  # the failing request decides, not an earlier setup call
    ],
)
def test_classify(statuses, ok, policy, expected):
    assert classify(statuses, ok, policy) == expected


def req(method, path, status, perm):
    return {"method": method, "path": path, "status": status, "accepted_permissions": perm}


def test_required_permission_comes_from_the_mutating_request_not_the_lookups_before_it():
    create_branch = [
        req("GET", "/repos/o/r", 200, "metadata=read"),
        req("GET", "/repos/o/r/git/ref/heads/main", 200, "contents=read"),
        req("POST", "/repos/o/r/git/refs", 201, "contents=write; contents=write,workflows=write"),
    ]
    assert required_permission(create_branch) == "contents=write; contents=write,workflows=write"
    assert decisive(create_branch)["method"] == "POST"


def test_installation_token_exchange_is_never_the_decisive_request():
    reqs = [req("POST", "/app/installations/1/access_tokens", 201, None), req("GET", "/search/repositories", 200, "allows_permissionless_access=true")]
    assert decisive(reqs)["path"] == "/search/repositories"
    assert required_permission(reqs) == "allows_permissionless_access=true"
    assert required_permission([req("POST", "/app/installations/1/access_tokens", 201, "x=y")]) is None


def test_required_permission_falls_back_to_an_earlier_header_and_handles_none():
    assert required_permission([req("GET", "/a", 200, "issues=read"), req("GET", "/b", 302, None)]) == "issues=read"
    assert required_permission([req("GET", "/a", 200, None)]) is None
    assert required_permission([]) is None


def test_fmt_permissions_is_stable():
    assert fmt_permissions({"issues": "write", "contents": "read"}) == "contents=read, issues=write"


def test_probe_maps_every_registered_tool_to_exactly_one_toolset():
    mapping = _tool_toolsets()
    declared = []
    for toolset in Toolset:
        declared += re.findall(r'name="([a-z_]+)"', (Path("src/tools") / f"{toolset.value}_tools.py").read_text(encoding="utf-8"))
    assert sorted(mapping) == sorted(declared) and len(declared) == len(set(declared))  # no tool name used twice
    assert len(mapping) == 46
    assert all(t in TOOLSET_RISK for t in mapping.values())


def test_probe_refuses_any_repo_except_the_sandbox(monkeypatch, capsys):
    import sys

    from scripts import probe_tools

    monkeypatch.setattr(sys, "argv", ["probe_tools.py", "--repo", "web25"])
    assert probe_tools.main() == 2
    assert "only runs against a repo named mcp-sandbox" in capsys.readouterr().err


def test_merge_partial_replaces_only_the_named_tools_and_keeps_the_rest():
    from scripts.probe_tools import merge_partial

    old = {
        "meta": {"run_id": "r1", "generated_at": "t1"},
        "results": [{"tool": "a", "outcome": "ok"}, {"tool": "b", "outcome": "not_found"}],
        "raw_endpoint_probes": [{"tool": "get_me"}],
        "created_in_sandbox": ["branch x"],
    }
    new = {
        "meta": {"run_id": "r2", "generated_at": "t2"},
        "results": [{"tool": "b", "outcome": "ok"}, {"tool": "c", "outcome": "ok"}],
        "raw_endpoint_probes": [],
        "created_in_sandbox": ["issue #9"],
    }
    merged = merge_partial(old, new, {"b"})
    assert {(r["tool"], r["outcome"]) for r in merged["results"]} == {("a", "ok"), ("b", "ok")}  # c was not requested
    assert merged["raw_endpoint_probes"] == [{"tool": "get_me"}] and merged["created_in_sandbox"] == ["branch x", "issue #9"]
    assert merged["meta"]["run_id"] == "r1" and merged["meta"]["partial_updates"] == [{"tools": ["b"], "run_id": "r2", "at": "t2"}]
