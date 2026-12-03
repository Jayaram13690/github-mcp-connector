"""Seed the sandbox repository with objects the Phase 4 probes need. Developer tool, not production code.

    $env:PYTHONPATH = "src"
    uv run python scripts/seed_sandbox.py --dry-run          # read-only: shows what is there and what is missing
    uv run python scripts/seed_sandbox.py                    # creates only what is missing

Creates (only if missing), all through the connector as a machine client, never on the default branch:
  - branch  probe/feature  with docs/notes.txt (two commits)
  - an open pull request   probe/feature -> default branch
  - label   probe
  - an issue "Probe issue" carrying that label, with two comments
Requires the workflow file .github/workflows/sandbox-ci.yml to exist on the default branch already (added by hand in the
GitHub web UI, because the App has no Workflows permission), so branch pushes produce workflow runs.
Safe to run repeatedly. Uses the sandbox repo only.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from fastmcp.exceptions import ToolError

Call = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]

BRANCH = "probe/feature"
NOTES = "docs/notes.txt"
WORKFLOW = ".github/workflows/sandbox-ci.yml"
WORKFLOW_ALTERNATES = (WORKFLOW, ".github/workflows/sandbox-ci.yaml")  # GitHub accepts both extensions
LABEL = "probe"
ISSUE_TITLE = "Probe issue"
PR_TITLE = "Probe pull request"


@dataclass
class Report:
    actions: list[str] = field(default_factory=list)  # what was (or would be) created
    found: list[str] = field(default_factory=list)  # what already existed
    facts: dict[str, Any] = field(default_factory=dict)


class MissingWorkflow(RuntimeError):
    pass


def _missing(exc: ToolError) -> bool:
    return "not found" in str(exc).lower()


async def seed(call: Call, owner: str, repo: str, *, default_branch: str = "main", dry_run: bool = False) -> Report:
    r = Report()
    base = {"owner": owner, "repo": repo}

    def note_found(what: str) -> None:
        r.found.append(what)

    async def act(what: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        r.actions.append(what)
        return {} if dry_run else await call(tool, args)

    # 0. precondition: the workflow exists on the default branch
    workflow = None
    for path in WORKFLOW_ALTERNATES:
        try:
            await call("get_file_contents", {**base, "path": path})
            workflow = path
            break
        except ToolError as exc:
            if not _missing(exc):
                raise
    if workflow is None:
        raise MissingWorkflow(
            f"{WORKFLOW} (or .yaml) is missing on the default branch. Add it in the GitHub web UI first (see docs/PHASE4_PLAN.md)."
        )
    note_found(f"workflow {workflow}")

    # 1. branch
    branches = {b["name"] for b in (await call("list_branches", base))["items"]}
    if BRANCH in branches:
        note_found(f"branch {BRANCH}")
    else:
        await act(f"create branch {BRANCH}", "create_branch", {**base, "branch": BRANCH, "idempotency_key": "seed-branch-v1"})

    # 2. file with two commits on the branch (only when the file is missing)
    try:
        await call("get_file_contents", {**base, "path": NOTES, "ref": BRANCH})
        note_found(f"file {NOTES} on {BRANCH}")
    except ToolError as exc:
        if not _missing(exc):
            raise
        await act(
            f"commit {NOTES} (1/2) on {BRANCH}", "create_or_update_file",
            {**base, "path": NOTES, "branch": BRANCH, "content": "sandbox probe file\n", "message": "Add probe notes", "idempotency_key": "seed-file-1-v1"},
        )
        sha = None
        if not dry_run:
            sha = (await call("get_file_contents", {**base, "path": NOTES, "ref": BRANCH}))["sha"]
        await act(
            f"commit {NOTES} (2/2) on {BRANCH}", "create_or_update_file",
            {**base, "path": NOTES, "branch": BRANCH, "content": "sandbox probe file\nsecond line\n", "message": "Update probe notes",
             **({"sha": sha} if sha else {}), "idempotency_key": "seed-file-2-v1"},
        )

    # 3. pull request
    open_prs = (await call("list_pull_requests", {**base, "state": "open"}))["items"]
    pr = next((p for p in open_prs if p["head"] == BRANCH), None)
    if pr:
        note_found(f"open pull request #{pr['number']}")
        r.facts["pull_request"] = pr["number"]
    else:
        created = await act(
            f"open pull request {BRANCH} -> default", "create_pull_request",
            {**base, "title": PR_TITLE, "head": BRANCH, "base": default_branch, "body": "Created by the Phase 4 seed script.", "idempotency_key": "seed-pr-v1"},
        )
        r.facts["pull_request"] = created.get("number")

    # 4. label
    if dry_run:
        r.actions.append(f"ensure label {LABEL} (created if missing)")
    else:
        try:
            await call("label_write", {**base, "method": "create", "name": LABEL, "color": "5319e7", "description": "Phase 4 probe", "idempotency_key": "seed-label-v1"})
            r.actions.append(f"create label {LABEL}")
        except ToolError as exc:
            if "already" in str(exc).lower() or "could not process" in str(exc).lower():
                note_found(f"label {LABEL}")
            else:
                raise

    # 5. issue with two comments
    issues = (await call("list_issues", {**base, "state": "all"}))["items"]
    issue = next((i for i in issues if i["title"] == ISSUE_TITLE), None)
    if issue:
        note_found(f"issue #{issue['number']}")
        number = issue["number"]
    else:
        created = await act(
            f"create issue '{ISSUE_TITLE}'", "issue_write",
            {**base, "method": "create", "title": ISSUE_TITLE, "body": "Seeded for the Phase 4 probe.", "labels": [LABEL], "idempotency_key": "seed-issue-v1"},
        )
        number = created.get("number")
    r.facts["issue"] = number
    if number:
        have = (await call("get_issue_comments", {**base, "number": number}))["items"] if issue else []
        for n in range(len(have), 2):
            await act(f"comment {n + 1}/2 on issue #{number}", "add_issue_comment", {**base, "number": number, "body": f"Probe comment {n + 1}", "idempotency_key": f"seed-comment-{n + 1}-v1"})

    # 6. workflow runs (read only)
    runs = (await call("list_workflow_runs", base))["items"]
    r.facts["workflow_runs"] = len(runs)
    return r


async def ensure_inline_comment(api: Any, token: str, owner: str, repo: str, pr: int, *, dry_run: bool = False) -> str:
    """Make sure the pull request has one inline review comment, so add_reply_to_pull_request_comment has a target.

    No connector tool creates an inline comment (create_pull_request_review takes no line comments), so this is the one
    call made straight to the GitHub API with the App's installation token. Sandbox only. Returns 'found' or 'created'.
    """
    base = f"/repos/{owner}/{repo}/pulls/{pr}"
    if await api.get_json(token, f"{base}/comments"):
        return "found"
    if dry_run:
        return "would create"
    head = (await api.get_json(token, base))["head"]["sha"]
    await api.send_json(token, "POST", f"{base}/comments", {"body": "Inline probe comment (reply target)", "commit_id": head, "path": NOTES, "line": 1, "side": "RIGHT"})
    return "created"


async def main_async(owner: str, repo: str, installation_id: int, default_branch: str, dry_run: bool) -> int:
    from fastmcp import Client

    from auth.app_jwt import PemAppJwtSigner
    from auth.installation_tokens import GitHubAppInstallationTokens
    from auth.token_source import CallerContext
    from config import READ_TOOLSETS, Toolset, load_settings
    from github import HttpxGitHubClient
    from main import create_server
    from policy import Principal, PrincipalType

    settings = load_settings(enable_repos_write=True, enable_issues_write=True, enable_pull_requests_write=True)
    if settings.github_app_private_key is None or not settings.github_app_id:
        print("error: set GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY_FILE in .env", file=sys.stderr)
        return 2
    api = HttpxGitHubClient(settings)
    principal = Principal(
        PrincipalType.MACHINE, settings.tenant_id, "client:seed-script",
        toolsets=frozenset({*READ_TOOLSETS, Toolset.REPOS_WRITE, Toolset.ISSUES_WRITE, Toolset.PULL_REQUESTS_WRITE}),
        repo_allowlist=frozenset({f"{owner}/{repo}".lower()}), installation_id=installation_id,
    )
    installs = GitHubAppInstallationTokens(settings.github_app_id, PemAppJwtSigner(settings.github_app_private_key.get_secret_value()), api)

    class TokenSource:
        def principal(self) -> Principal:
            return principal

        async def current(self) -> CallerContext:
            return CallerContext(principal, await installs.token_for(principal))

    mcp = create_server(settings, api=api, token_source=TokenSource())
    try:
        async with Client(mcp) as client:
            async def call(tool: str, args: dict[str, Any]) -> dict[str, Any]:
                return (await client.call_tool(tool, args)).data

            try:
                report = await seed(call, owner, repo, default_branch=default_branch, dry_run=dry_run)
            except MissingWorkflow as exc:
                print(f"STOP: {exc}", file=sys.stderr)
                return 1
            if report.facts.get("pull_request"):
                inline = await ensure_inline_comment(api, await installs.token_for(principal), owner, repo, report.facts["pull_request"], dry_run=dry_run)
                (report.found if inline == "found" else report.actions).append(f"inline review comment on PR #{report.facts['pull_request']} ({inline})")
    finally:
        await api.aclose()

    print(("DRY RUN: nothing was changed. " if dry_run else "") + f"Sandbox {owner}/{repo}")
    for line in report.found:
        print(f"  found    {line}")
    for line in report.actions:
        print(f"  {'would ' if dry_run else 'did   '} {line}")
    print("  facts:", report.facts)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--owner", default="Jayaram13690")
    parser.add_argument("--repo", default="mcp-sandbox")
    parser.add_argument("--installation-id", type=int, default=188514452)
    parser.add_argument("--default-branch", default="main", help="the sandbox default branch (PR base)")
    parser.add_argument("--dry-run", action="store_true", help="read-only: report what is found and what would be created")
    args = parser.parse_args()
    if args.repo != "mcp-sandbox":
        print("refusing: this script only seeds a repo named mcp-sandbox", file=sys.stderr)
        return 2
    return asyncio.run(main_async(args.owner, args.repo, args.installation_id, args.default_branch, args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
