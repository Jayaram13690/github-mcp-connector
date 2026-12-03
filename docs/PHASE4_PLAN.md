# Phase 4: finish live verification and build the toolset compatibility matrix

Status: Steps 1 and 2 done (3 Dec 2026). Checkpoint C1 (machine-path results): `docs/matrix/machine_results.json`. Steps 3 and 4 done: user-path results (`docs/matrix/user_results.json`, 42 of 45 tools) and the matrix (`docs/TOOLSET_MATRIX.md`). Step 5 (code changes) and Step 6 (lock-in tests) done: per-tool `callers`, permission-aware error messages, `list_pull_request_review_comments`, `ENABLE_UNVERIFIED_TOOLS`, and `tests/integration/test_matrix_lockin.py`. Open: user-path run of the new tool; `get_latest_release` is ambiguous (no releases in the sandbox).

## 1. Goal
For every tool (46 defined after Step 5) and each caller type (signed-in user, machine client), record what really happens against GitHub,
which GitHub permission the endpoint needs, and make the connector offer each caller only the tools that work for it.

## 2. Decisions (locked; change any before Step 1 if you disagree)
| # | Decision | Choice | Why |
|---|---|---|---|
| D1 | How to probe the **user** path | A checklist prompt run in Claude Code, audit log as evidence | Needs a browser sign-in; avoids a dev-only token path |
| D2 | `create_repository`, `fork_repository` | **No real calls.** Mark as unsupported / keep off | `create_repository` needs broader permissions than we grant; `fork_repository` is untested (docs say Apps can fork) |
| D3 | Where tests may write | **`Jayaram13690/mcp-sandbox` only** | Private throwaway repo; nothing else touched |
| D4 | App permissions | **Administration removed** before probing | Not needed; would blur results |
| D5 | Destructive tools | Probed on the **user path only** | Machine clients can never use them by policy |

## 3. Scope
**In:** sandbox fixture, probe harness, user-path checklist, matrix, per-tool caller support, permission-mapping fixes, clearer
403 messages, lock-in tests, docs.
**Out (later phases):** Redis and deployment, rate limits and kill switch, metrics, new tools (`push_files`, check runs,
security toolsets), other hosts (claude.ai, Gemini CLI, VS Code, Foundry, Strands).

## 4. Prerequisites
- Server and tunnel running; App installed on `mcp-sandbox` (installation 188514452); private key at `C:\secrets\acme-app.pem`.
- Administration permission removed (D4). Check with `python -m cli.appinfo`.
- Clean working tree (Phase 2 and 3 work committed).

## 5. Steps

### Step 1: Sandbox fixture
**Deliverable:** `mcp-sandbox` contains: README, a second text file, a feature branch with one extra commit, one open pull
request, one issue with two comments, one label, and a workflow with a `workflow_dispatch` trigger that has run at least once
(so runs, jobs and logs exist).
**How:** a throwaway machine client with issue, repo and pull-request write toolsets seeds everything except the workflow file.
Writing `.github/workflows/*` needs the **Workflows: write** permission, which the App does not have and will not get. **You**
paste one small YAML file through the GitHub web UI (I provide it). Then `run_workflow` triggers the first run.
**Done when:** `list_pull_requests`, `get_issue_comments`, `list_workflow_runs`, `list_workflow_jobs` and `get_job_logs` all return data.

### Step 2: Machine-path probe harness (developer script)
**Deliverable:** `scripts/probe_tools.py` plus `docs/matrix/machine_results.json`.
**How:** runs in-process against real GitHub. It builds the real server with the real installation-token provider, a
throwaway client granted every non-destructive toolset, and a recording wrapper around the GitHub client. For each tool it
calls once with valid sandbox arguments and records: tool, risk, outcome (ok / denied / error), HTTP status, and GitHub's
`x-accepted-github-permissions` header. A pause between calls keeps it far below rate limits.
**Done when:** every non-destructive tool has a recorded machine result, and the client is revoked afterwards.

> **Checkpoint C1:** I show you the machine-path results before anything else changes.

### Step 3: User-path checklist
**Deliverable:** `docs/PROBE_PROMPTS.md` and `docs/matrix/user_results.json`.
**How:** an opt-in setting `LOG_GITHUB_CALLS=true` makes the client log, per GitHub call: method, path, status and the
permission header (never tokens or query strings). You sign in with Claude Code and paste one prompt that exercises each tool
on the sandbox, including: `delete_file` with its approval flow, `update_pull_request_branch`, the review tools, `label_write`,
`run_workflow`, `rerun_workflow_run`, `cancel_workflow_run`, and the **omitted-branch** write in a fresh conversation. I read
the audit log and the new call log to record the results.
**Done when:** every tool except the D2 pair has a recorded user result.

> **Checkpoint C2:** I show you the full matrix before writing code.

### Step 4: Matrix
**Deliverable:** `docs/TOOLSET_MATRIX.md`, generated from the two JSON files by `scripts/build_matrix.py`.
Columns: tool, toolset, risk, user result, machine result, permission GitHub requires, permission we request, notes.
**Done when:** no tool has an unexplained cell.

### Step 5: Code changes driven by the matrix
| Change | Detail |
|---|---|
| Per-tool caller support | Replace `user_only` with `callers` (set of caller types) on each tool. Hidden from unsupported callers at list time, refused again at call time (as `user_only` is today) |
| Permission mapping | Fix `auth/permissions.py` wherever a tool's required permission differs from what installation tokens request |
| Error messages | On a 403, use the permission header to say which permission is missing; keep the generic text only when unknown |
| Unsupported tools | Remove from the registry, or keep behind a flag with a note, any tool that cannot work with App tokens |
| Opt-in call log | `LOG_GITHUB_CALLS` setting (default off), with redaction tests |
**Done when:** the connector offers each caller only tools marked OK for it.

### Step 6: Lock-in tests and docs
- A test loads `docs/matrix/*.json` and fails if any tool's declared `callers` disagree with the recorded results.
- Tests for caller visibility, the new 403 messages, and the call log's redaction.
- Update `docs/RUNBOOK.md`, `docs/IMPLEMENTATION_PLAN.md` and the README tool list.

## 6. Who does what
| Step | You | Me |
|---|---|---|
| Prereqs | Remove Administration; commit earlier work | Verify with `cli.appinfo` |
| 1 | Paste the workflow YAML in the web UI | Seed the rest, trigger the first run |
| 2 | Review C1 | Build and run the probe |
| 3 | Sign in and paste the checklist prompt | Read audit and call logs, record results |
| 4 | Review C2 | Generate the matrix |
| 5-6 | Review the diff | Code, tests, docs |

## 7. Hypotheses to confirm or refute
1. `get_teams`, `get_team_members` fail for machines (no org members permission) and may fail for users on a personal account.
2. `search_*` behave differently under installation tokens (possibly limited to installed repos).
3. `get_job_logs` differs under installation tokens because of the log redirect.
4. `create_repository` is unsupported with App tokens; `fork_repository` was not tested live (GitHub's docs say it works with Apps installed on both accounts).
5. Some write tools expose permission-mapping gaps for machine clients.

## 8. Risks and mitigations
| Risk | Mitigation |
|---|---|
| Sandbox leftovers (no delete-branch tool) | Few objects; list them in the final report; manual cleanup on GitHub |
| Probe hits a rate limit | Pauses between calls; volume is small |
| GitHub behaviour differs from docs | That is why we probe; the matrix records actual results |
| A probe call has an unintended side effect | Sandbox only; write calls use distinctive titles; machine client revoked after the run |
| Opt-in call log leaks data | Method, path, status and header only; redaction test; default off |

## 9. Rollback
All changes are additive and flag-controlled. No data migration. Reverting the commits restores the previous behaviour.

## 10. Test plan
Existing suite stays green (about 290 tests). New: caller-visibility tests, 403-message tests, call-log redaction tests, matrix
lock-in test, permission-mapping table test.

## 11. Definition of done
- Every tool except the D2 pair has a recorded result per caller type in `docs/TOOLSET_MATRIX.md`.
- No caller is offered a tool known not to work for it.
- Our requested permissions match GitHub's reported requirements, or each difference is explained.
- The full suite passes, including the lock-in test.
- Probe clients are revoked; sandbox leftovers are listed.
- Runbook, plan and README are updated; work is committed in focused commits.

## 12. Commits
1. `feat(github): opt-in call log with permission header`
2. `feat(tools): per-tool caller support replaces user_only`
3. `fix(auth): permission mapping and clearer 403 messages`
4. `test: matrix lock-in, visibility and redaction tests`
5. `docs: probe scripts, results, toolset matrix and runbook updates`

## 13. Order and checkpoints
Prereqs -> Step 1 -> Step 2 -> **C1** -> Step 3 -> Step 4 -> **C2** -> Step 5 -> Step 6.

## 14. Next phase after this
Phase 5: production foundation (Redis, stable domain and hosting, secrets manager, Docker, separate production App, CI).
