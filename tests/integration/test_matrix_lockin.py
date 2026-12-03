"""The recorded probe results are the contract. These tests fail when the code and the matrix drift apart.

Inputs: docs/matrix/machine_results.json, docs/matrix/user_results.json, docs/TOOLSET_MATRIX.md (all generated from live runs).
If you add or change a tool: re-run the probes (scripts/probe_tools.py, docs/PROBE_PROMPTS.md), then scripts/build_matrix.py.
"""

import json
from pathlib import Path

import pytest
from fastmcp import Client

from auth.permissions import TOOLSET_PERMISSIONS
from config import READ_TOOLSETS, Toolset
from main import create_server
from policy import Principal, PrincipalType
from scripts.build_matrix import MACHINE, OUT, USER, build_rows, load, render, satisfied
from tests.conftest import FakeGitHub, FakeTokenSource, make_settings

ALL_FLAGS = dict(
    enable_repos_write=True, enable_issues_write=True, enable_pull_requests_write=True, enable_actions_write=True,
    enable_repos_destructive=True, enable_pull_requests_destructive=True, enable_unverified_tools=True,
)
# Deliberate, documented gaps. Adding a tool here is a decision, not a convenience.
USER_PATH_NOT_YET_RUN = {
    "get_team_members": "needs an organisation team (personal account)",
    "create_repository": "decision D2: not exercised",
    "fork_repository": "decision D2: not exercised",
    "list_pull_request_review_comments": "added in Phase 4 step 5; machine path verified, user path pending",
}
EXPECTED_PERMISSION_GAPS = {
    "get_teams": "GitHub requires the organisation permission members=read; the App does not have it",
    "get_team_members": "same requirement as get_teams",
}

machine_results, user_results = load(MACHINE), load(USER)


def visible_tools(principal: Principal) -> set[str]:
    import asyncio

    async def go() -> set[str]:
        mcp = create_server(make_settings(**ALL_FLAGS), api=FakeGitHub(), token_source=FakeTokenSource(principal))
        async with Client(mcp) as c:
            return {t.name for t in await c.list_tools()}

    return asyncio.run(go())


MACHINE_PRINCIPAL = Principal(
    PrincipalType.MACHINE, "t", "client:mc_lockin",
    toolsets=frozenset({*READ_TOOLSETS, Toolset.REPOS_WRITE, Toolset.ISSUES_WRITE, Toolset.PULL_REQUESTS_WRITE, Toolset.ACTIONS_WRITE}),
    repo_allowlist=frozenset({"o/r"}), installation_id=1,
)
USER_PRINCIPAL = Principal(PrincipalType.USER, "t", "1", login="u")
machine_visible, user_visible = visible_tools(MACHINE_PRINCIPAL), visible_tools(USER_PRINCIPAL)


# ---------------------------------------------------------------- visibility == recorded results
@pytest.mark.parametrize("tool", sorted(machine_results))
def test_machine_visibility_matches_what_was_recorded(tool):
    outcomes = {r["outcome"] for r in machine_results[tool]}
    if outcomes == {"hidden"}:
        assert tool not in machine_visible, f"{tool} was hidden from machines in the probe but the code offers it"
    elif outcomes != {"skipped"}:
        assert tool in machine_visible, f"{tool} worked for machines in the probe but the code hides it"


@pytest.mark.parametrize("tool", sorted(user_results))
def test_user_visibility_matches_what_was_recorded(tool):
    assert tool in user_visible, f"{tool} was run as a user in the probe but the code does not offer it to users"


def test_every_tool_the_server_can_offer_has_a_recorded_result_on_some_path():
    recorded = set(machine_results) | set(user_results)
    assert user_visible <= recorded, f"tools with no recorded result at all: {sorted(user_visible - recorded)}"


def test_every_tool_has_a_user_result_unless_it_is_a_documented_gap():
    missing = {t for t in user_visible if t not in user_results}
    assert missing == set(USER_PATH_NOT_YET_RUN), f"undocumented gaps: {sorted(missing ^ set(USER_PATH_NOT_YET_RUN))}"


def test_every_tool_has_a_machine_result_recorded():
    machine_relevant = machine_visible | {t for t in user_visible if t not in machine_visible}
    assert machine_relevant <= set(machine_results), f"no machine result for: {sorted(machine_relevant - set(machine_results))}"


def test_user_only_and_destructive_tools_are_hidden_from_machines():
    assert {"get_me", "get_teams", "get_team_members", "delete_file", "merge_pull_request", "create_repository"}.isdisjoint(machine_visible)
    assert {"get_me", "get_teams", "get_team_members"} <= user_visible


# ------------------------------------------------------------ permission mapping == what GitHub said
def recorded_requirements():
    for source in (machine_results, user_results):
        for tool, results in source.items():
            for r in results:
                if r.get("required_permission"):
                    yield tool, Toolset(r["toolset"]), r["required_permission"]


@pytest.mark.parametrize("tool,toolset,header", sorted(set((t, ts.value, h) for t, ts, h in recorded_requirements())))
def test_our_requested_permissions_cover_what_github_requires(tool, toolset, header):
    ours = TOOLSET_PERMISSIONS[Toolset(toolset)]  # the CURRENT mapping, not the value stored at probe time
    result = satisfied(header, ours)
    if tool in EXPECTED_PERMISSION_GAPS:
        assert result is False, f"{tool} is listed as a known gap but is now covered: remove it from EXPECTED_PERMISSION_GAPS"
    else:
        assert result is not False, f"{tool}: GitHub requires '{header}' but {toolset} requests {ours}"


def test_merge_needs_contents_write_and_the_mapping_keeps_it():
    """GitHub reported contents=write for the merge call; a trimmed mapping would silently break merges."""
    assert TOOLSET_PERMISSIONS[Toolset.PULL_REQUESTS_DESTRUCTIVE]["contents"] == "write"


# ----------------------------------------------------------------------- the document is current
def test_the_committed_matrix_document_matches_the_recorded_results():
    meta = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))["meta"]  # noqa: E731
    expected = render(build_rows(machine_results, user_results), meta(MACHINE), meta(USER))
    assert Path(OUT).read_text(encoding="utf-8") == expected, "docs/TOOLSET_MATRIX.md is stale: run scripts/build_matrix.py"
