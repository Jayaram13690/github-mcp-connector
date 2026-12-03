import json

import pytest

from scripts.build_user_results import AUDIT, CALLS, build, outcome_from_audit, read_log


def audit(rid, tool, outcome, actor="user:193224489", toolset="issues", risk="R"):
    return {"logger": AUDIT, "request_id": rid, "actor": actor, "tool": tool, "toolset": toolset, "risk": risk, "outcome": outcome, "ts": "t"}


def call(rid, method, path, status, perm=None):
    return {"logger": CALLS, "request_id": rid, "method": method, "path": path, "status": status, "accepted_permissions": perm}


@pytest.mark.parametrize(
    "audit_outcome,expected",
    [
        ("ok", "ok"), ("replay", "ok"), ("approval_requested", "approval_requested"),
        ("denied", "policy_denied"), ("denied:protected_branch", "policy_denied"), ("denied:approval_invalid", "policy_denied"),
        ("error:403", "denied"), ("error:404", "not_found"), ("error:422", "precondition"), ("error:409", "precondition"),
        ("error:429", "rate_limited"), ("error:500", "error"), ("error:upstream", "error"), ("error:auth", "error"),
    ],
)
def test_outcome_mapping(audit_outcome, expected):
    assert outcome_from_audit(audit_outcome) == expected


def test_pairs_audit_with_github_calls_by_request_id_and_keeps_the_decisive_permission():
    records = [
        call("r1", "GET", "/repos/o/r", 200, "metadata=read"),
        call("r1", "GET", "/repos/o/r/git/ref/heads/main", 200, "contents=read"),
        call("r1", "POST", "/repos/o/r/git/refs", 201, "contents=write; contents=write,workflows=write"),
        audit("r1", "create_branch", "ok", toolset="repos_write", risk="W"),
        call("r2", "GET", "/repos/o/r/issues/9", 404, "issues=read"),
        audit("r2", "get_issue", "error:404"),
    ]
    out = build(records)["results"]
    branch, issue = out
    assert (branch["tool"], branch["outcome"], branch["http_status"]) == ("create_branch", "ok", 201)
    assert branch["required_permission"] == "contents=write; contents=write,workflows=write"  # the mutating call, not the lookups
    assert len(branch["requests"]) == 3
    assert (issue["outcome"], issue["http_status"], issue["required_permission"]) == ("not_found", 404, "issues=read")


def test_only_user_actors_are_included_and_machines_are_ignored():
    records = [audit("r1", "get_issue", "ok"), audit("r2", "get_issue", "ok", actor="machine:client:mc_1")]
    assert [r["tool"] for r in build(records)["results"]] == ["get_issue"]
    assert len(build(records, actor_prefix="machine:")["results"]) == 1


def test_policy_denials_and_approval_previews_have_no_github_call_and_that_is_fine():
    records = [
        audit("r1", "create_or_update_file", "denied:protected_branch", toolset="repos_write", risk="W"),
        audit("r2", "delete_file", "approval_requested", toolset="repos_destructive", risk="D"),
    ]
    out = build(records)["results"]
    assert [r["outcome"] for r in out] == ["policy_denied", "approval_requested"]
    assert all(r["requests"] == [] and r["http_status"] is None for r in out)


def test_installation_token_exchange_is_not_the_decisive_request():
    records = [
        call("r1", "POST", "/app/installations/1/access_tokens", 201),
        call("r1", "GET", "/repos/o/r/issues", 200, "issues=read"),
        audit("r1", "list_issues", "ok"),
    ]
    [r] = build(records)["results"]
    assert (r["http_status"], r["required_permission"]) == (200, "issues=read")


def test_read_log_skips_noise_and_keeps_only_audit_and_call_lines(tmp_path):
    log = tmp_path / "server.log"
    lines = [
        "python-dotenv could not parse statement",
        "{not json",
        json.dumps({"logger": "uvicorn.access", "message": "x"}),
        json.dumps(audit("r1", "get_issue", "ok")),
        json.dumps(call("r1", "GET", "/x", 200)),
        "",
    ]
    log.write_text("\n".join(lines), encoding="utf-8")
    assert [r["logger"] for r in read_log(log)] == [AUDIT, CALLS]


def test_script_reports_a_missing_log_file(monkeypatch, capsys, tmp_path):
    import sys

    from scripts import build_user_results

    monkeypatch.setattr(sys, "argv", ["build_user_results.py", "--log", str(tmp_path / "nope.log")])
    assert build_user_results.main() == 2
    assert "not found" in capsys.readouterr().err


def test_a_refused_call_does_not_define_the_required_permission_from_its_lookup():
    """The omitted-branch refusal looked up the default branch (metadata=read) and then wrote nothing."""
    records = [
        call("r1", "GET", "/repos/o/r", 200, "metadata=read"),
        audit("r1", "create_or_update_file", "denied:protected_branch", toolset="repos_write", risk="W"),
        call("r2", "GET", "/repos/o/r/contents/a.txt", 200, "contents=read"),
        audit("r2", "delete_file", "approval_requested", toolset="repos_destructive", risk="D"),
    ]
    denied, preview = build(records)["results"]
    assert denied["outcome"] == "policy_denied" and denied["required_permission"] is None and denied["http_status"] is None
    assert preview["outcome"] == "approval_requested" and preview["required_permission"] is None
    assert denied["requests"] and preview["requests"]  # the lookups are still recorded as evidence
