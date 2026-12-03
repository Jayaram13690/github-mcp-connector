import pytest

from scripts.build_matrix import alternatives, build_rows, label, parse_perms, render, satisfied


def res(tool, outcome, toolset="issues", risk="R", perm=None, ours="issues=read, metadata=read"):
    return {"tool": tool, "toolset": toolset, "risk": risk, "outcome": outcome, "required_permission": perm, "our_permissions": ours}


@pytest.mark.parametrize(
    "header,expected",
    [
        ("issues=read", [{"issues": "read"}]),
        ("issues=write; pull_requests=write", [{"issues": "write"}, {"pull_requests": "write"}]),
        ("contents=write; contents=write,workflows=write", [{"contents": "write"}, {"contents": "write", "workflows": "write"}]),
        ("allows_permissionless_access=true", []),
        (None, []),
        ("", []),
    ],
)
def test_alternatives(header, expected):
    assert alternatives(header) == expected


@pytest.mark.parametrize(
    "header,ours,expected",
    [
        ("issues=read", {"issues": "read"}, True),
        ("issues=read", {"issues": "write"}, True),  # write covers read
        ("issues=write", {"issues": "read"}, False),
        ("issues=write; pull_requests=write", {"pull_requests": "write"}, True),  # either is enough
        ("contents=write,workflows=write", {"contents": "write"}, False),  # both are needed together
        ("contents=write; contents=write,workflows=write", {"contents": "write"}, True),
        ("allows_permissionless_access=true", {}, None),
        (None, {"issues": "read"}, None),
    ],
)
def test_satisfied(header, ours, expected):
    assert satisfied(header, ours) is expected


def test_labels():
    assert label([res("t", "ok")], "t") == "ok"
    assert label([res("t", "approval_requested"), res("t", "policy_denied"), res("t", "ok")], "t") == "ok (approval flow)"
    assert label([res("t", "ok"), res("t", "precondition")], "t") == "ok (some calls: precondition)"
    assert label([res("t", "hidden")], "t") == "hidden (by policy)"
    assert label([res("t", "skipped")], "t") == "skipped"
    assert label([res("t", "not_found")], "t") == "not found"
    assert label(None, "t") == "not run"
    assert label(None, "create_repository") == "skipped (D2)"


def test_rows_combine_both_paths_and_flag_a_permission_gap():
    machine = {
        "get_issue": [res("get_issue", "ok", perm="issues=read")],
        "needs_more": [res("needs_more", "ok", perm="contents=write", ours="contents=read, metadata=read")],
        "get_me": [res("get_me", "hidden", toolset="context")],
    }
    user = {"get_issue": [res("get_issue", "ok", perm="issues=read")], "get_me": [res("get_me", "ok", toolset="context")]}
    rows = {r["tool"]: r for r in build_rows(machine, user)}
    assert (rows["get_issue"]["user"], rows["get_issue"]["machine"], rows["get_issue"]["fit"]) == ("ok", "ok", "yes")
    assert (rows["get_me"]["user"], rows["get_me"]["machine"]) == ("ok", "hidden (by policy)")
    assert rows["needs_more"]["fit"] == "NO" and rows["needs_more"]["user"] == "not run"
    assert rows["get_me"]["note"].startswith("User-only")  # explanation attached from NOTES


def test_render_headline_counts_and_lists_gaps():
    machine = {"a": [res("a", "ok", perm="issues=read")], "b": [res("b", "ok", perm="contents=write", ours="contents=read")]}
    user = {"a": [res("a", "ok", perm="issues=read")]}
    text = render(build_rows(machine, user), {"generated_at": "M"}, {"generated_at": "U"})
    assert "**2 tools. 1 work for both" in text
    assert "Permission gaps (GitHub needs more than we request): **b**" in text
    assert text.count("\n| `") == 2
