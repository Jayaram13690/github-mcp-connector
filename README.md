# GitHub MCP Connector

Remote MCP server (FastMCP 4.2.6, Streamable HTTP, stateless) exposing read-only GitHub tools.
The connector is its own OAuth authorization server in front of GitHub: hosts receive
audience-bound connector JWTs, GitHub tokens stay server-side (encrypted), and there is no
token passthrough and no Dynamic Client Registration.

## Layout

```
src/
  main.py            composition root (create_server / create_app / run)
  config/            validated settings (fails closed), toolset + risk enums
  auth/              GitHub provider (no DCR), redirect policy, storage, token source
  policy/            Principal + deny-by-default PolicyEngine
  github/            httpx client (retry GET only, circuit breaker), DTOs, validators, errors
  service/           business logic per toolset (tools stay thin)
  tools/             one module per toolset + registry (flag-gated registration)
  web/               /health, /readyz, request-id / body-limit middleware
  observability/     JSON logging with redaction, audit stream
tests/               unit / integration / security
```

## Run

```
cp .env.example .env        # fill in values (see comments)
uv run python src/main.py
curl localhost:8000/health
```

Endpoints: `/mcp` (auth required), `/health` (liveness, public), `/readyz` (Redis ping),
`/.well-known/oauth-protected-resource/mcp`, `/.well-known/oauth-authorization-server`,
`/authorize`, `/token`. Test: `uv run python -m pytest`.

**Operating guide:** `docs/RUNBOOK.md` has every command, the GitHub App create/install steps, the Cloudflare tunnel setup for human and machine identity, operations and troubleshooting.

## Machine identity (unattended agents)

```
python -m cli.admin machine-client create --owner platform-team --installation-id 123456 \n    --repo myorg/api --repo myorg/web [--toolset issues --toolset issues_write ...] [--days 90]
python -m cli.admin machine-client list | rotate <id> | revoke <id>
python -m cli.admin machine-client update <id> [--add-repo o/r] [--remove-repo o/r] [--repo o/r ...]
                                               [--add-toolset t] [--remove-toolset t] [--toolset t ...]
                                               [--disable | --enable]
python -m cli.admin service-key create --client-id <id> | revoke <key_id>
```

- `POST /oauth/machine-token` (`grant_type=client_credentials`, body or HTTP Basic) returns a 15-minute
  connector JWT (`aud` = `/mcp`). Use it as `Authorization: Bearer`. This is **not** the `/token` endpoint that
  the OAuth metadata advertises (that one serves interactive clients and rejects `client_credentials`), so
  agents must be configured with `/oauth/machine-token` explicitly. Not yet tested against Strands/AgentCore/Foundry.
- Failed-attempt throttling is keyed by client id and source IP, in process. Anyone who knows an agent's client
  id can trigger its lockout for a few minutes; put a gateway rate limit in front for multi-replica deployments.
- Foundry-style static bearers: a **service key** (`ghmcp_sk_...`), hashed at rest, <= 90 days, revocable.
- Machine clients are read-only unless an admin lists write toolsets explicitly, are limited to an
  allowlist of repos in one installation, and can never use destructive tools. GitHub calls use an installation
  token minted per client scope (least-privilege permissions derived from the toolsets). Revoking or editing a
  client takes effect on the next request: authorization is re-read from the registry, not trusted from the token.
- Needs `ENABLE_MACHINE_AUTH=true`, `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_FILE`, and `REDIS_URL` (or
  `MACHINE_STORE_DIR` for development).

## Write tools (all flags off by default)

| Flag | Tools |
|---|---|
| `ENABLE_REPOS_WRITE` | create_branch, create_or_update_file (fork_repository: unverified, see below) |
| `ENABLE_ISSUES_WRITE` | add_issue_comment, update_issue_comment, issue_write, label_write (create/update only) |
| `ENABLE_PULL_REQUESTS_WRITE` | create_pull_request, update_pull_request, update_pull_request_branch, create_pull_request_review, add_reply_to_pull_request_comment |
| `ENABLE_ACTIONS_WRITE` | run_workflow, rerun_workflow_run, cancel_workflow_run |
| `ENABLE_REPOS_DESTRUCTIVE` | delete_file (approval required). create_repository: unverified, see below |
| `ENABLE_PULL_REQUESTS_DESTRUCTIVE` | merge_pull_request (approval required) |

Every write tool requires an `idempotency_key`: the same key and arguments replays the stored result; the
same key with different arguments is rejected. Writes are never auto-retried. Destructive tools are two-step:
the first call changes nothing and returns an `approval_id` bound to the caller, tool and exact arguments
(single use, 5-minute expiry), and the call is repeated with that id.

**What the approval does and does not guarantee.** Enforced by the server: no one-shot destructive call, and an
approval only works for the same caller, tool and exact arguments, once, before it expires. *Not* enforced: that a
human saw it. The model receives the `approval_id` and could repeat the call itself. A human gate depends on the
host prompting the user for tools marked `destructiveHint`; a server-enforced one would need MCP elicitation
(stateful sessions, while this server runs `stateless_http`). Destructive toolsets are a global flag, not the
per-tenant opt-in the plan describes.
**Unverified tools.** `fork_repository` and `create_repository` have never been exercised against real GitHub (the first
needs the Administration permission, which the App does not have), so they are **not registered** unless
`ENABLE_UNVERIFIED_TOOLS=true`, even when their toolsets are on.

**Tool support per caller.** `docs/TOOLSET_MATRIX.md` records, for every tool, what happened for a signed-in user and for a
machine client and which permission GitHub says each endpoint needs. It is generated from live probe results, and
`tests/integration/test_matrix_lockin.py` fails if tool visibility, the permission mapping or the document drift from them.
Each tool declares the caller types it supports; unsupported callers never see it. Denied calls name the missing App
permission when GitHub reports it.

**Protected branches.** `PROTECTED_BRANCHES` (default `["main","master"]`, glob patterns, `[]` = off) blocks
`create_or_update_file`, `delete_file` and `create_branch` from touching matching branches. An omitted `branch`
resolves to the repo's real default branch first, so forgetting to name a branch cannot commit to it. Destructive
calls are refused before an approval preview is offered. Merging a pull request into a protected base is
deliberately allowed (it is the point of that tool, and it needs approval).
`delete_repository` does not exist. A tool the caller's policy denies is hidden from `tools/list`.

## Status vs. the implementation plan

Built: Phases 1-3 (see above), Phase 4 (machine identity: admin CLI, `/oauth/machine-token`,
service keys, installation-token minting, MultiAuth), and the Phase 5 *tool definitions* with idempotency,
approvals and audit records.

Not built / not verified: Phase 0 spikes against a real GitHub App (live OAuth, live installation tokens, which
endpoints accept GitHub App tokens); `push_files`, `sub_issue_write`, pending-review tools, and the security,
code-scanning, discussions, projects, orgs/users, governance and Copilot toolsets; metrics, rate limits and
the kill switch; docs/ guides. The Phase 5 exit criterion (security review of D-tier tools) is still open.
Unverified against real GitHub: installation-token exchange and the permission sets requested for it
(tested with fakes only), and whether `create_repository` (`/user/repos`) and `update_pull_request_branch` work
with GitHub App tokens.
Known limits: idempotency serialises duplicates per process only (no atomic set-if-absent in the shared
store); the machine-token failure throttle is per process; the registry index used by `list` is not
concurrency-safe against simultaneous admin commands. Docker build not run.
