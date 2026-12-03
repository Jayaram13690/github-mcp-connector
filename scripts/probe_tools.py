"""Phase 4 machine-path probe. Developer tool, not production code.

    $env:PYTHONPATH = "src"
    uv run python scripts/probe_tools.py            # writes docs/matrix/machine_results.json

Runs every non-destructive tool once against the sandbox repo (mcp-sandbox) as an in-process MACHINE principal with real
GitHub installation tokens, and records for each tool: outcome, HTTP status, and the permission GitHub says the endpoint
needs (the x-accepted-github-permissions response header, captured on successes AND on 403/404).

Write tools create a few throwaway objects in the sandbox (branch, file, PR, issue, label, comments, workflow runs).
Destructive tools are not callable by machine clients by policy, and fork/create_repository are not exercised (decision D2).
Seed the sandbox first: scripts/seed_sandbox.py.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from fastmcp.exceptions import ToolError

OWNER = "Jayaram13690"
REPO = "mcp-sandbox"
OUT = Path("docs/matrix/machine_results.json")
PAUSE_SECONDS = 0.4


@dataclass
class Result:
    tool: str
    toolset: str
    risk: str
    outcome: str  # ok | precondition | denied | not_found | policy_denied | rate_limited | error | hidden | skipped
    http_status: int | None = None
    required_permission: str | None = None  # GitHub's x-accepted-github-permissions, if it sent one
    our_permissions: str = ""
    detail: str = ""
    requests: list[dict[str, Any]] = field(default_factory=list)


def classify(statuses: list[int], ok: bool, policy_denied: bool) -> str:
    """Map what happened to a small vocabulary. 'precondition' means the endpoint was reached and permitted but the
    current state refused it (409/422/405): that is evidence the permission and caller type work."""
    if ok:
        return "ok"
    if policy_denied:
        return "policy_denied"
    if not statuses:
        return "error"
    last = statuses[-1]
    if last == 403:
        return "denied"
    if last == 404:
        return "not_found"
    if last in (405, 409, 422):
        return "precondition"
    if last == 429:
        return "rate_limited"
    return "error"


def decisive(requests: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The request that carries the tool's real work: the last one that is not the installation-token exchange.
    For a write tool that is the mutating call (not the lookups before it)."""
    real = [r for r in requests if not r["path"].startswith("/app/installations")]
    return real[-1] if real else None


def required_permission(requests: list[dict[str, Any]]) -> str | None:
    """GitHub's x-accepted-github-permissions for the decisive request, falling back to the last one that sent it."""
    d = decisive(requests)
    if d and d.get("accepted_permissions"):
        return d["accepted_permissions"]
    for r in reversed([r for r in requests if not r["path"].startswith("/app/installations")]):
        if r.get("accepted_permissions"):
            return r["accepted_permissions"]
    return None


def merge_partial(old: dict[str, Any], new: dict[str, Any], only: set[str]) -> dict[str, Any]:
    """Replace the results of `only` tools in an existing run; keep all other results, raw probes and metadata."""
    merged = dict(old)
    merged["results"] = [r for r in old["results"] if r["tool"] not in only] + [r for r in new["results"] if r["tool"] in only]
    merged["created_in_sandbox"] = [*old.get("created_in_sandbox", []), *new.get("created_in_sandbox", [])]
    meta = dict(old["meta"])
    meta.setdefault("partial_updates", []).append({"tools": sorted(only), "run_id": new["meta"]["run_id"], "at": new["meta"]["generated_at"]})
    merged["meta"] = meta
    return merged


def fmt_permissions(perms: dict[str, str]) -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(perms.items()))


async def run(args: argparse.Namespace) -> int:
    from fastmcp import Client

    from auth.app_jwt import PemAppJwtSigner
    from auth.installation_tokens import GitHubAppInstallationTokens
    from auth.permissions import TOOLSET_PERMISSIONS, permissions_for
    from auth.token_source import CallerContext
    from config import READ_TOOLSETS, TOOLSET_RISK, Toolset, load_settings
    from github import HttpxGitHubClient
    from github.errors import GitHubError
    from main import create_server
    from policy import Principal, PrincipalType

    settings = load_settings(
        enable_repos_write=True, enable_issues_write=True, enable_pull_requests_write=True, enable_actions_write=True,
        enable_repos_destructive=True, enable_pull_requests_destructive=True,  # registered, so we can see they are hidden
    )
    if settings.github_app_private_key is None or not settings.github_app_id:
        print("error: set GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY_FILE in .env", file=sys.stderr)
        return 2

    current: list[dict[str, Any]] = []

    def observe(method: str, path: str, status: int, headers: Any) -> None:
        current.append({"method": method, "path": path, "status": status, "accepted_permissions": headers.get("x-accepted-github-permissions")})

    api = HttpxGitHubClient(settings, on_response=observe)
    granted = frozenset({*READ_TOOLSETS, Toolset.REPOS_WRITE, Toolset.ISSUES_WRITE, Toolset.PULL_REQUESTS_WRITE, Toolset.ACTIONS_WRITE})
    principal = Principal(
        PrincipalType.MACHINE, settings.tenant_id, "client:probe-script", toolsets=granted,
        repo_allowlist=frozenset({f"{OWNER}/{REPO}".lower()}), installation_id=args.installation_id,
    )
    installs = GitHubAppInstallationTokens(settings.github_app_id, PemAppJwtSigner(settings.github_app_private_key.get_secret_value()), api)

    class TokenSource:
        def principal(self) -> Principal:
            return principal

        async def current(self) -> CallerContext:
            return CallerContext(principal, await installs.token_for(principal))

    mcp = create_server(settings, api=api, token_source=TokenSource())
    run_id = format(int(time.time()) % 10**8, "x")
    results: list[Result] = []
    facts: dict[str, Any] = {"run_id": run_id, "created": []}

    async with Client(mcp) as client:
        visible = {t.name for t in await client.list_tools()}
        every_tool = {t.name for t in await _all_tools(settings)}
        tool_toolset = _tool_toolsets()  # which toolset owns each tool, read from the registration modules

        async def probe(tool: str, arguments: dict[str, Any], note: str = "") -> dict[str, Any] | None:
            if args.only and tool not in args.only:
                return None
            toolset = tool_toolset[tool]
            current.clear()
            outcome, detail, data = "error", "", None
            try:
                res = await client.call_tool(tool, arguments)
                data = res.data
                outcome, detail = "ok", _summarize(data)
            except ToolError as exc:
                text = str(exc)
                statuses = [r["status"] for r in current if r["status"] >= 400]
                outcome = classify(statuses, ok=False, policy_denied=text.startswith("Not permitted") and not current)
                detail = text[:200]
            except GitHubError as exc:  # should not happen through the tool layer, but never crash the probe
                outcome, detail = "error", exc.safe_message[:200]
            results.append(Result(
                tool=tool, toolset=toolset.value, risk=TOOLSET_RISK[toolset].value, outcome=outcome,
                http_status=(decisive(current) or {}).get("status"),
                required_permission=required_permission(current),
                our_permissions=fmt_permissions(TOOLSET_PERMISSIONS[toolset]),
                detail=(note + " " + detail).strip(), requests=[dict(r) for r in current],
            ))
            print(f"  {outcome:<14} {tool:<34} {results[-1].http_status or '-':<4} {results[-1].required_permission or ''}")
            await asyncio.sleep(PAUSE_SECONDS)
            return data if outcome == "ok" else None

        def skip(tool: str, reason: str, outcome: str = "skipped") -> None:
            if args.only and tool not in args.only:
                return
            toolset = tool_toolset[tool]
            results.append(Result(tool=tool, toolset=toolset.value, risk=TOOLSET_RISK[toolset].value, outcome=outcome,
                                  our_permissions=fmt_permissions(TOOLSET_PERMISSIONS[toolset]), detail=reason))
            print(f"  {outcome:<14} {tool:<34} -    {reason[:60]}")

        B = {"owner": OWNER, "repo": REPO}
        print(f"Probing {OWNER}/{REPO} as machine client; run id {run_id}")
        print(f"Installation token permissions requested: {fmt_permissions(permissions_for(granted))}\n")

        # -- tools the machine cannot see (user-only / destructive) -------------------------------------
        hidden = [] if args.only else sorted(every_tool - visible)
        for tool in hidden:
            toolset = tool_toolset[tool]
            reason = "destructive: machine clients may never use it" if TOOLSET_RISK[toolset].value == "D" else "user-only tool: hidden from machine clients"
            results.append(Result(tool=tool, toolset=toolset.value, risk=TOOLSET_RISK[toolset].value, outcome="hidden",
                                  our_permissions=fmt_permissions(TOOLSET_PERMISSIONS[toolset]), detail=reason))
            print(f"  {'hidden':<14} {tool:<34} -    {reason}")

        # -- read tools --------------------------------------------------------------------------------
        print("\nread tools")
        await probe("whoami", {})
        await probe("search_repositories", {"query": f"repo:{OWNER}/{REPO}"})
        await probe("search_code", {"query": f"sandbox repo:{OWNER}/{REPO}"})
        await probe("get_file_contents", {**B, "path": "README.md"})
        await probe("get_repository_tree", {**B, "tree_sha": "HEAD", "recursive": True})
        await probe("list_branches", B)
        commits = await probe("list_commits", B)
        if commits and commits["items"]:
            await probe("get_commit", {**B, "ref": commits["items"][0]["sha"]})
        await probe("list_tags", B)
        await probe("list_releases", B)
        await probe("get_latest_release", B, note="404 here may only mean 'no releases exist'.")
        await probe("search_issues", {"query": f"probe repo:{OWNER}/{REPO}"})
        await probe("list_issues", {**B, "state": "all"})
        await probe("get_issue", {**B, "number": args.issue})
        await probe("get_issue_comments", {**B, "number": args.issue})
        await probe("search_pull_requests", {"query": f"probe repo:{OWNER}/{REPO}"})
        await probe("list_pull_requests", {**B, "state": "all"})
        await probe("get_pull_request", {**B, "number": args.pr})
        await probe("get_pull_request_files", {**B, "number": args.pr})
        await probe("get_pull_request_reviews", {**B, "number": args.pr})
        await probe("list_pull_request_review_comments", {**B, "number": args.pr})
        runs = await probe("list_workflow_runs", B)
        run_row = runs["items"][0] if runs and runs["items"] else None
        job_id = None
        if run_row:
            await probe("get_workflow_run", {**B, "run_id": run_row["id"]})
            jobs = await probe("list_workflow_jobs", {**B, "run_id": run_row["id"]})
            job_id = jobs["items"][0]["id"] if jobs and jobs["items"] else None
        if job_id:
            await probe("get_job_logs", {**B, "job_id": job_id})

        # -- write tools (sandbox only) ----------------------------------------------------------------
        print("\nwrite tools")
        key = lambda name: f"p4-{run_id}-{name}"  # noqa: E731
        branch, path = f"probe/p4-{run_id}", f"docs/p4-{run_id}.txt"
        branch_created = bool(await probe("create_branch", {**B, "branch": branch, "idempotency_key": key("branch")}))
        if branch_created:
            facts["created"].append(f"branch {branch}")
            created = await probe("create_or_update_file", {**B, "path": path, "branch": branch, "content": "probe\n", "message": "probe: add file", "idempotency_key": key("file1")})
            if created:
                got = await probe("get_file_contents", {**B, "path": path, "ref": branch}, note="(setup for update)")
                if got and got.get("sha"):
                    await probe("create_or_update_file", {**B, "path": path, "branch": branch, "content": "probe\nupdated\n", "message": "probe: update file", "sha": got["sha"], "idempotency_key": key("file2")}, note="(update existing file)")
        skip("fork_repository", "not exercised (decision D2): not tested live. GitHub's docs say fork works with GitHub Apps installed on both the source and destination accounts")

        comment = await probe("add_issue_comment", {**B, "number": args.issue, "body": f"probe comment {run_id}", "idempotency_key": key("comment")})
        if comment:
            await probe("update_issue_comment", {**B, "comment_id": comment["id"], "body": f"probe comment {run_id} (edited)", "idempotency_key": key("comment-edit")})
        issue = await probe("issue_write", {**B, "method": "create", "title": f"Probe P4 {run_id}", "body": "created by the probe", "idempotency_key": key("issue")})
        if issue:
            facts["created"].append(f"issue #{issue['number']}")
            await probe("issue_write", {**B, "method": "update", "number": issue["number"], "state": "closed", "idempotency_key": key("issue-close")}, note="(close it again)")
        label = f"probe-p4-{run_id}"
        if await probe("label_write", {**B, "method": "create", "name": label, "color": "0e8a16", "idempotency_key": key("label")}):
            facts["created"].append(f"label {label}")
            await probe("label_write", {**B, "method": "update", "name": label, "color": "d93f0b", "description": "probe", "idempotency_key": key("label-edit")}, note="(update)")

        pr = (
            await probe("create_pull_request", {**B, "title": f"Probe P4 {run_id}", "head": branch, "base": "main", "body": "created by the probe", "idempotency_key": key("pr")})
            if branch_created
            else None
        )
        if pr:
            facts["created"].append(f"pull request #{pr['number']}")
            await probe("update_pull_request", {**B, "number": pr["number"], "title": f"Probe P4 {run_id} (renamed)", "idempotency_key": key("pr-edit")})
            await probe("update_pull_request_branch", {**B, "number": pr["number"], "idempotency_key": key("pr-update-branch")}, note="expected 422: the base has no new commits.")
            await probe("create_pull_request_review", {**B, "number": pr["number"], "event": "COMMENT", "body": "probe review", "idempotency_key": key("review")})
            await probe("update_pull_request", {**B, "number": pr["number"], "state": "closed", "idempotency_key": key("pr-close")}, note="(close it again)")
        skip("add_reply_to_pull_request_comment", "needs an inline review comment id; no tool creates one. Test on the user path after adding a comment in the web UI")

        if run_row:
            dispatched = await probe("run_workflow", {**B, "workflow_id": "sandbox-ci.yaml", "ref": "probe/feature", "inputs": {"note": f"probe {run_id}"}, "idempotency_key": key("dispatch")})
            await asyncio.sleep(3)
            latest = await probe("list_workflow_runs", {**B}, note="(find the run to cancel)")
            target = None
            if latest:
                active = [r for r in latest["items"] if r["status"] in ("queued", "in_progress", "waiting", "pending")]
                target = (active or latest["items"])[0]
            if target:
                await probe("cancel_workflow_run", {**B, "run_id": target["id"], "idempotency_key": key("cancel")}, note=f"(run was {target['status']}; a completed run gives 409)")
            done = [r for r in (runs["items"] if runs else []) if r["status"] == "completed"]
            if done:
                await probe("rerun_workflow_run", {**B, "run_id": done[0]["id"], "idempotency_key": key("rerun")})

        # -- hidden user-only endpoints, probed at the HTTP level with the installation token -----------------
        print("\nuser-scoped endpoints with an installation token (raw HTTP, to confirm why they are hidden)")
        raw: list[dict[str, Any]] = []
        token = await installs.token_for(principal)
        for label_, path_ in () if args.only else (("get_me", "/user"), ("get_teams", f"/orgs/{OWNER}/teams")):
            current.clear()
            try:
                await api.get_json(token, path_)
                status = "ok"
            except GitHubError as exc:
                status = f"{exc.status}: {exc.safe_message[:80]}"
            raw.append({"tool": label_, "path": path_, "result": status, "accepted_permissions": required_permission(current)})
            print(f"  {label_:<22} GET {path_:<28} -> {status}")

    await api.aclose()
    payload = {
        "meta": {
            "kind": "machine", "owner": OWNER, "repo": REPO, "installation_id": args.installation_id, "run_id": run_id,
            "app_permissions_requested_for_installation_token": permissions_for(granted),
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        "results": [asdict(r) for r in results],
        "raw_endpoint_probes": raw,
        "created_in_sandbox": facts["created"],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if args.only and OUT.exists():  # partial run: replace only these tools' results, keep everything else
        payload = merge_partial(json.loads(OUT.read_text(encoding="utf-8")), payload, set(args.only))
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _print_summary(results, facts)
    return 0


async def _all_tools(settings: Any) -> list[Any]:
    """Every tool the server registers when all flags are on, regardless of caller (an admin-style principal)."""
    from fastmcp import Client

    from main import create_server
    from policy import Principal, PrincipalType

    class Everyone:
        def principal(self) -> Principal:
            return Principal(PrincipalType.USER, "t", "all")

        async def current(self):  # noqa: ANN202
            raise RuntimeError("not used for listing")

    from github import HttpxGitHubClient

    api = HttpxGitHubClient(settings)
    try:
        async with Client(create_server(settings, api=api, token_source=Everyone())) as c:
            return await c.list_tools()
    finally:
        await api.aclose()


def _tool_toolsets() -> dict[str, Any]:
    """tool name -> Toolset, read from the registration modules so the probe cannot drift from the code."""
    import re

    from config import Toolset

    mapping: dict[str, Toolset] = {}
    tools_dir = Path("src/tools")
    for toolset in Toolset:
        src = (tools_dir / f"{toolset.value}_tools.py").read_text(encoding="utf-8")
        for name in re.findall(r'name="([a-z_]+)"', src):
            mapping[name] = toolset
    return mapping


def _summarize(data: Any) -> str:
    if isinstance(data, dict):
        if isinstance(data.get("items"), list):
            return f"{len(data['items'])} items"
        if "total_count" in data:
            return f"total_count={data['total_count']}"
    return "ok"


def _print_summary(results: list[Result], facts: dict[str, Any]) -> None:
    from collections import Counter

    counts = Counter(r.outcome for r in results)
    print("\nsummary:", dict(counts))
    unexplained = [r for r in results if r.outcome in ("denied", "not_found", "error", "policy_denied", "rate_limited")]
    if unexplained:
        print("needs attention:")
        for r in unexplained:
            print(f"  {r.outcome:<12} {r.tool:<30} {r.http_status} {r.detail[:90]}")
    print("created in sandbox:", facts["created"] or "nothing")
    print(f"wrote {OUT}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--installation-id", type=int, default=188514452)
    parser.add_argument("--pr", type=int, default=3, help="the seeded pull request number")
    parser.add_argument("--issue", type=int, default=4, help="the seeded issue number")
    parser.add_argument("--repo", default=REPO)
    parser.add_argument("--only", nargs="+", default=[], metavar="TOOL", help="probe only these tools and merge into the existing results")
    args = parser.parse_args()
    if args.repo != "mcp-sandbox":
        print("refusing: the probe only runs against a repo named mcp-sandbox", file=sys.stderr)
        return 2
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
