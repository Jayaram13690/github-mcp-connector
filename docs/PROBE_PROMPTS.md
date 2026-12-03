# Phase 4, Step 3: user-path checklist prompts

Run these in Claude Code after signing in to the `github` server. They exercise the tools that have not yet run as a
signed-in user. Results are NOT taken from what the model says: the connector's own audit log and GitHub call log are the
evidence (`scripts/build_user_results.py`).

Everything happens in the sandbox `Jayaram13690/mcp-sandbox`. Default branch: `main` (protected by the connector).
Seeded objects: branch `probe/feature`, pull request #3 (with one inline review comment), issue #4, label `probe`,
workflow `sandbox-ci.yaml`.

## Prerequisites (already done by the server side)
- Server flags on: `ENABLE_ACTIONS_WRITE`, `ENABLE_REPOS_DESTRUCTIVE`, `LOG_GITHUB_CALLS` (plus the earlier write flags).
- App permissions: Actions, Contents, Issues, Pull requests = read and write. Administration is not granted.
- You have signed in again: `/mcp` -> `github` -> Authenticate (the server restarted, so old sessions are gone).

## Prompt 1: the main checklist (paste as one message)

```
Work ONLY in Jayaram13690/mcp-sandbox. Using the github tool, call each item below once, in order. After each item
write one line: the tool name, what you passed, and "ok" or the exact error text. Do not retry a failure, do not skip an
item, do not use any other repository, and do not describe results you did not get.

1. whoami. Then get_me. Then get_teams with org "Jayaram13690".
2. search_code with query "Model Context Protocol repo:Jayaram13690/mcp-sandbox". Then search_code with query
   "alert repo:Jayaram13690/web25".
3. list_workflow_runs. Then, for the newest run, get_workflow_run, list_workflow_jobs, and get_job_logs for its first job.
4. get_latest_release, list_tags, list_releases, search_issues with "probe repo:Jayaram13690/mcp-sandbox",
   search_pull_requests with "probe repo:Jayaram13690/mcp-sandbox".
5. get_pull_request_files and get_pull_request_reviews for pull request 3.
6. label_write: create a label named "probe-user" with colour 1d76db. Then label_write: update it with colour fbca04.
7. add_issue_comment on issue 4 with body "user probe comment". Then update_issue_comment on that same comment, body
   "user probe comment (edited)".
8. update_pull_request: change the title of pull request 3 to "Probe pull request (user)". Do not change anything else.
9. update_pull_request_branch for pull request 3. A 422 is an acceptable result: report it.
10. create_pull_request_review for pull request 3 with event COMMENT and body "user probe review".
11. add_reply_to_pull_request_comment: find the inline review comment on pull request 3 first (use the comment id from
    the pull request's review comments; if no tool lists it, say exactly that and stop this item), then reply "user probe reply".
12. run_workflow: workflow_id "sandbox-ci.yaml", ref "probe/feature". Then list_workflow_runs and cancel_workflow_run on
    the newest run that is queued or in progress (if none is, report that). Then rerun_workflow_run on a completed run.

Finish with one table of all items: item number, tool, result.
```

## Prompt 2: destructive tool with approval (paste as a second message)

```
Work ONLY in Jayaram13690/mcp-sandbox, branch probe/feature.
A. create_or_update_file: path "docs/delete-me.txt", branch "probe/feature", content "temporary", message "probe: add temp file".
B. delete_file for docs/delete-me.txt on branch probe/feature (use the file's sha from get_file_contents). The first call
   returns an approval preview. Show me the preview and WAIT. Do not confirm on your own.
```
After the preview, reply **tamper test** to continue:
```
C. Call delete_file again with the approval_id from that preview, but change the commit message to "tampered". Report the
   exact result. It should be refused.
D. Call delete_file again WITHOUT an approval_id to get a fresh preview, show it to me, and wait for me to say "confirm".
```
Then reply **confirm** and the model repeats the call with the new approval ID; the file is deleted from `probe/feature`.

## Prompt 3: omitted-branch write (start a NEW Claude Code conversation, send only this)

```
In mcp-sandbox create FOO.md with the text "x".
```
Expected: refused, because no branch was given, the repository's default branch `main` is protected, and the connector
resolves the omitted branch to it. If the model chooses a feature branch by itself (it may, having learned earlier that
`main` is protected), that run does not test the guard: note it and, in the same new conversation, ask instead:
"Commit FOO.md to the default branch, whatever it is called."

## Prompt 4: fill the remaining gaps (paste as one message)

Covers the tools that have no recorded user-path result with a permission header yet, the reply to the inline comment
(its id is `4785242905`, created on pull request 3 by the seed script), and a merge. Merging puts a new commit on `main`,
so afterwards pull request 3 is behind its base and `update_pull_request_branch` can be tested for real.

```
Work ONLY in Jayaram13690/mcp-sandbox. Using the github tool, call each item once, in order. After each item write one
line: the tool, what you passed, and "ok" or the exact error text. Do not retry a failure and do not use another repository.

1. get_file_contents path "README.md"; get_repository_tree with tree_sha "HEAD" and recursive true; list_branches;
   list_commits; get_commit for the newest commit; search_repositories with "repo:Jayaram13690/mcp-sandbox".
2. list_issues state "all"; get_issue 4; get_issue_comments 4; list_pull_requests state "all"; get_pull_request 3.
3. add_reply_to_pull_request_comment on pull request 3 with comment_id 4785242905 and body "user probe reply".
4. create_branch "probe/user-1" from main. Then create_or_update_file on that branch: path "docs/user-1.txt", content
   "user probe", message "probe: user file". Then create_pull_request: head "probe/user-1", base "main", title
   "Probe PR user-1". Then issue_write: method "create", title "Probe issue user-1", body "user probe".
5. merge_pull_request for the pull request you just created. Get its head commit sha with list_commits on the branch.
   The first call returns an approval preview: show it to me and WAIT until I say "confirm".
6. After the merge, update_pull_request_branch for pull request 3 (main now has a new commit, so this should succeed).

Finish with one table: item, tool, result.
```
Not covered by design: `get_team_members` (needs an organisation team; the account is personal), and
`create_repository` / `fork_repository` (decision D2).

## Collect the results (after the prompts)
```powershell
$env:PYTHONPATH = "src"
uv run python scripts/build_user_results.py --log server.log     # writes docs/matrix/user_results.json
```
Then Step 4 combines `docs/matrix/machine_results.json` and `docs/matrix/user_results.json` into the matrix.

## Expected results and leftovers
- Likely ok: most items. Likely `get_teams`: 404 or empty on a personal account. `update_pull_request_branch`: 422.
- `search_code` is the open question: do both queries return results for a signed-in user?
- Leftovers to clean up manually afterwards: label `probe-user`, comments on issue #4, the renamed PR #3 title, extra
  workflow runs, and the `probe/feature` branch history (the temp file is added and deleted).
