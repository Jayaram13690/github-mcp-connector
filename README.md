# GitHub MCP Connector

A remote [MCP](https://modelcontextprotocol.io) server that lets AI hosts (Claude Code, claude.ai, agent frameworks) work with GitHub.
Built with FastMCP 4.2.6 (Streamable HTTP, stateless). It is its own OAuth authorization server in front of GitHub: hosts receive
audience-bound connector tokens, GitHub tokens stay server-side (encrypted), and there is no token passthrough and no Dynamic Client Registration.

**46 tools:** 28 read, 15 write, 3 destructive. Only the read tools are on by default. Write tools are switched on per toolset
(see [Write tools](#write-tools)), and destructive tools need a two-step approval. Two identities are supported:

| Identity | Who | How it signs in | GitHub token it uses |
|---|---|---|---|
| **Human** | A person using Claude Code or claude.ai | Browser sign-in with GitHub (OAuth, PKCE) | The person's own token, within what the GitHub App is installed on |
| **Machine** | An unattended agent | Client id and secret, or a static service key | A short-lived GitHub App installation token, limited to its repos and toolsets |

`docs/RUNBOOK.md` is the full operating guide (every command, GitHub App details, operations, troubleshooting).
`docs/OFFICIAL_TOOL_DEFINITIONS.md` defines each tool from GitHub's official docs; `docs/TOOLSET_MATRIX.md` records what was verified live.

## Setup

You need: Python 3.12+, [uv](https://docs.astral.sh/uv/), a GitHub account, and a public HTTPS address for the server.
Commands below are PowerShell (Windows); other shells need the equivalent syntax.

### 1. Install and test
```powershell
uv sync
uv run python -m pytest -q          # all tests should pass (1 is skipped on Windows)
$env:PYTHONPATH = "src"             # once per PowerShell window: every `python -m ...` below needs it
```
(bash: `export PYTHONPATH=src`.) Without it, `python -m main` and `python -m cli.admin` fail with "No module named ...".

### 2. Public URL: Cloudflare quick tunnel
GitHub's sign-in redirect and Claude need a reachable HTTPS address. **The Cloudflare quick tunnel is the only option set up and
tested in this project.** It needs no account and is for development only: the URL changes every time the tunnel restarts, and
Cloudflare terminates TLS. ngrok, a named Cloudflare tunnel, or `localhost` for Claude Code on the same PC may work but are
untested here; production needs your own domain and TLS (see `docs/PRODUCTION_PLAN.md`).
```powershell
winget install --id Cloudflare.cloudflared      # once; open a NEW terminal afterwards
cloudflared tunnel --url http://localhost:8000
```
It prints `https://<random-words>.trycloudflare.com`. Call that `<URL>`. Keep the window open. A `502 Bad gateway` means the
connector is not running yet.

### 3. Create the GitHub App
GitHub -> Settings -> Developer settings -> GitHub Apps -> New GitHub App. Key settings (full table in the runbook, section 2.2):

| Field | Value |
|---|---|
| Callback URL | `<URL>/oauth/github/callback` (exact, no trailing slash) |
| Expire user authorization tokens | On |
| Request user authorization during installation | On |
| Webhook | Off |
| Where can it be installed | Only on this account |
| Permissions | Metadata: Read. Contents, Issues, Pull requests, Actions: **Read** to start (raise to Read and write only for write tools you enable). **Never grant Administration.** |

Then: generate a **client secret**, install the App on the repositories you want (Only select repositories), and for machine
identity also generate a **private key** (`.pem`) and note the **App ID**. `uv run python -m cli.appinfo` prints the App ID,
permissions and installation ids once the key is in `.env`.

### 4. Configure `.env`
```powershell
cp .env.example .env                 # then edit; the file is git-ignored
uv run python -m cli.genkey          # prints APP_MASTER_KEY=...  (token-signing and storage keys are derived from it)
```
Minimum for human identity:
```
ENVIRONMENT=development
PUBLIC_BASE_URL=<URL>                # exactly the tunnel origin: no path, no trailing slash
GITHUB_APP_CLIENT_ID=<from the App page>
GITHUB_APP_CLIENT_SECRET=<from the App page>
APP_MASTER_KEY=<from cli.genkey>
```
Every other setting has a safe default; see [Configuration](#configuration).

### 5. Run
```powershell
uv run python -m main                # foreground; Ctrl+C stops it
Invoke-RestMethod http://localhost:8000/health
Invoke-RestMethod <URL>/health       # same, through the tunnel
```
Restart after any change to `.env` or code. Without `REDIS_URL`, sessions live in memory, so every person signs in again after a restart.

### 6. Connect as a human (Claude Code)
```powershell
claude mcp add --transport http github <URL>/mcp
claude                               # inside Claude Code: /mcp -> github -> Authenticate
```
Browser: connector consent page (Authorize) -> GitHub (Authorize). Then ask Claude to `call whoami` (expect `type: user`).

**If the tunnel URL changes:** update `PUBLIC_BASE_URL`, the App's callback URL, and the Claude Code entry (`claude mcp remove github`, then add it again), restart the server, and sign in again.

## Machine identity (unattended agents)

Enable once in `.env`, then restart:
```
ENABLE_MACHINE_AUTH=true
GITHUB_APP_ID=<number>
GITHUB_APP_PRIVATE_KEY_FILE=C:/secrets/your-app.pem        # outside the repo; forward slashes
MACHINE_STORE_DIR=.machine-store                           # local development; production uses REDIS_URL
```
Admin CLI (secrets are printed once and stored only as hashes):
```powershell
uv run python -m cli.admin machine-client create --owner platform-team --installation-id <id> --repo <owner>/<repo> [--toolset issues_write] [--days 90]
uv run python -m cli.admin machine-client list
uv run python -m cli.admin machine-client update <id> [--add-repo o/r] [--remove-repo o/r] [--add-toolset t] [--remove-toolset t] [--disable | --enable]
uv run python -m cli.admin machine-client rotate <id>
uv run python -m cli.admin machine-client revoke <id>
uv run python -m cli.admin service-key create --client-id <id> [--days 90]
uv run python -m cli.admin service-key revoke <key_id>
```
Get a token and call the server:
```powershell
$tok = Invoke-RestMethod -Method Post -Uri <URL>/oauth/machine-token -Body @{grant_type="client_credentials"; client_id="<id>"; client_secret="<secret>"}
# use $tok.access_token as: Authorization: Bearer <token>   (valid 15 minutes)
```
Or give a host a static service key: `claude mcp add --transport http github-agent <URL>/mcp --header "Authorization: Bearer <service key>"`.

- Machine clients are **read-only** unless a write toolset is granted, are limited to an allowlist of repos in one installation, and **can never use destructive tools**.
- Changes and revocations apply on the next request; authorization is re-read from the registry, not trusted from the token.
- Machine clients do not see the user-only tools (`get_me`, `get_teams`, `get_team_members`).
- The token endpoint is `/oauth/machine-token`, not the `/token` endpoint in the OAuth metadata. Not yet tested with Strands, AgentCore or Foundry.

## Write tools

All off by default. A write tool is usable only when the server flag is on **and** the GitHub App has the permission **and** (for machines) the client was granted the toolset.

| Flag | Tools | App permission |
|---|---|---|
| `ENABLE_REPOS_WRITE` | create_branch, create_or_update_file (fork_repository: unverified) | Contents: write |
| `ENABLE_ISSUES_WRITE` | add_issue_comment, update_issue_comment, issue_write, label_write | Issues: write |
| `ENABLE_PULL_REQUESTS_WRITE` | create_pull_request, update_pull_request, update_pull_request_branch, create_pull_request_review, add_reply_to_pull_request_comment | Pull requests: write, Contents: write |
| `ENABLE_ACTIONS_WRITE` | run_workflow, rerun_workflow_run, cancel_workflow_run | Actions: write |
| `ENABLE_REPOS_DESTRUCTIVE` | delete_file (create_repository: unverified) | Contents: write |
| `ENABLE_PULL_REQUESTS_DESTRUCTIVE` | merge_pull_request | Pull requests: write, Contents: write |

To turn one on: raise the App permission and accept it on the installation page, set the flag in `.env`, restart, and have people sign in again.

Safeguards on every write: an `idempotency_key` is required (same key and arguments replay the stored result; writes are never auto-retried),
protected branches (`PROTECTED_BRANCHES`, default `main` and `master`) cannot be written to, and every call is audited.
Destructive tools are two-step: the first call changes nothing and returns an `approval_id` bound to the caller, tool and exact arguments
(single use, 5 minutes); the call is repeated with that id. The server cannot prove a human saw the preview; that depends on the host
prompting for tools marked `destructiveHint`.

`fork_repository` and `create_repository` have never been exercised against real GitHub, so they are not registered unless `ENABLE_UNVERIFIED_TOOLS=true`.

## Configuration

`.env.example` lists the settings you normally touch. Everything else has a default:

| Setting | Default | Purpose |
|---|---|---|
| `REDIS_URL` | none | Shared state; **required in production** (`rediss://` for TLS) |
| `ALLOWED_ORIGINS` | `[]` | Extra browser origins, JSON list (for example `["https://claude.ai"]`) |
| `MCP_OAUTH_CLIENTS` | `[]` | Pre-registered public clients for hosts without CIMD |
| `PROTECTED_BRANCHES` | `["main","master"]` | Branches writes must never touch; `[]` turns the guard off |
| `ENABLE_UNVERIFIED_TOOLS` | `false` | Also register fork_repository and create_repository |
| `LOG_GITHUB_CALLS` | `false` | Log method, path, status and required-permission header of each GitHub call (no tokens or bodies) |
| `HOST`, `PORT`, `LOG_LEVEL` | `0.0.0.0`, `8000`, `INFO` | Server binding and logging |
| `TENANT_ID` | `default` | Tenant label on audit records |
| `ENABLE_CONTEXT`, `_REPOS`, `_GIT`, `_ISSUES`, `_PULL_REQUESTS`, `_ACTIONS` | `true` | Read toolsets |
| `IDEMPOTENCY_TTL_SECONDS`, `APPROVAL_TTL_SECONDS`, `MACHINE_TOKEN_TTL_SECONDS` | `86400`, `300`, `900` | Lifetimes |
| `JWT_SIGNING_KEY` + `STORAGE_FERNET_KEY` | derived | Explicit keys instead of `APP_MASTER_KEY` (`cli.genkey --explicit`) |
| `GITHUB_API_VERSION` | `2022-11-28` | `X-GitHub-Api-Version` header sent to GitHub |

`ENVIRONMENT=production` fails closed: it requires an https `PUBLIC_BASE_URL` and `REDIS_URL`.

## Layout

```
src/
  main.py            composition root (create_server / create_app / run)
  config/            validated settings (fails closed), toolset and risk enums
  auth/              GitHub provider (no DCR), machine registry and tokens, installation tokens
  policy/            Principal, deny-by-default PolicyEngine, approvals
  github/            httpx client (retries GET only, circuit breaker), DTOs, validators, errors
  service/           business logic per toolset (tools stay thin), idempotency, branch guard
  tools/             one module per toolset + registry (flag-gated registration)
  web/               /health, /readyz, machine token route, request-id and body-limit middleware
  observability/     JSON logging with secret redaction, audit stream
  cli/               admin (machine clients, service keys), appinfo, genkey
tests/               unit / integration / security
scripts/             developer tools for the live verification matrix (not used at runtime)
docs/                runbook, setup guide, plans, tool definitions, verification matrix
```

Endpoints: `/mcp` (auth required), `/health` (liveness), `/readyz` (Redis ping), `/oauth/machine-token`, `/authorize`, `/token`,
`/.well-known/oauth-protected-resource/mcp`, `/.well-known/oauth-authorization-server`.

## Status

Verified live against a private sandbox repo: both identities, sign-in, installation tokens, and 44 of 46 tools (see `docs/TOOLSET_MATRIX.md`; `get_teams` needs an organisation permission the App deliberately lacks).

Not built yet (see `docs/PRODUCTION_PLAN.md`): per-person write grants, rate limits and a kill switch, metrics, Redis integration tests against a real Redis, deployment automation, an independent security review.

Known limits: idempotency serialises duplicates per process only; the machine-token failure throttle is per process; the registry index behind `list` is not safe against simultaneous admin commands; a `Dockerfile` exists but the image has not been built or run.
