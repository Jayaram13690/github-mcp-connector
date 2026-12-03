# Setting up the GitHub App and running the connector against real GitHub

The connector signs users in through a **GitHub App** (not an OAuth App, not a PAT). A GitHub App gives
short-lived user tokens, per-repository installation, and fine-grained permissions. This guide takes you from
nothing to a working login and a first tool call.

> Items marked **(verify)** have not been exercised against real GitHub yet. If one of them fails, note the
> exact error and the server log line; these are the plan's Phase 0 spikes.

## 0. What you need

| Need | Why |
|---|---|
| A GitHub account that can create a GitHub App (your own account, or an org you own) | Owns the App |
| A **test org or account with a test repo** | Install the App there. Don't start with production repos |
| A **public HTTPS URL** that reaches your machine | GitHub redirects the user's browser to it, and Claude needs HTTPS. Use a tunnel for local runs (section 1) |
| Python 3.12+ and `uv` | Run the connector |

## 1. Get a public HTTPS URL (local development)

Pick one. You only need the resulting `https://...` origin.

```
ngrok http 8000                      # prints https://<random>.ngrok-free.app
cloudflared tunnel --url http://localhost:8000     # prints https://<random>.trycloudflare.com
```

Use the origin **only** (no path, no trailing slash): `https://abc123.ngrok-free.app`.
Free tunnel URLs change every restart; when it changes you must update the GitHub App's callback URL and
`PUBLIC_BASE_URL`. A reserved domain avoids that.

## 2. Create the GitHub App

GitHub → **Settings → Developer settings → GitHub Apps → New GitHub App**
(for an org-owned App use the org's *Settings → Developer settings*).

| Field | Value |
|---|---|
| GitHub App name | Anything unique, e.g. `acme-mcp-connector-dev` |
| Homepage URL | Your `PUBLIC_BASE_URL` |
| **Callback URL** | `<PUBLIC_BASE_URL>/oauth/github/callback`, an **exact** match, no trailing slash |
| **Expire user authorization tokens** | ✅ on (8 h access tokens, rotating refresh tokens) |
| **Request user authorization (OAuth) during installation** | ✅ on |
| Webhook → Active | ❌ off (the connector uses no webhooks) |
| Where can this app be installed? | **Only on this account** |

### Permissions

Grant the minimum for the toolsets you enable. Start read-only:

| Permission | Level | Needed for |
|---|---|---|
| Repository → **Metadata** | Read | Always (GitHub adds it) |
| Repository → **Contents** | Read | `repos`, `git` toolsets |
| Repository → **Issues** | Read | `issues` |
| Repository → **Pull requests** | Read | `pull_requests` |
| Repository → **Actions** | Read | `actions` (workflow runs, jobs, logs) |
| Organization → **Members** | Read | `get_teams`, `get_team_members` (optional) |

Add write levels **only** when you turn the matching flag on:

| Flag | Raise to Write |
|---|---|
| `ENABLE_REPOS_WRITE`, `ENABLE_REPOS_DESTRUCTIVE` | Contents (+ Administration for `create_repository` **(verify)**) |
| `ENABLE_ISSUES_WRITE` | Issues |
| `ENABLE_PULL_REQUESTS_WRITE`, `ENABLE_PULL_REQUESTS_DESTRUCTIVE` | Pull requests, and **Contents: Read and write** (needed by `update_pull_request_branch` and merge) |
| `ENABLE_ACTIONS_WRITE` | Actions |

Changing an App's permissions later makes GitHub ask each installation owner to approve the change.

Click **Create GitHub App**.

## 3. Collect the four values the connector needs

On the App's settings page:

1. **Client ID**: shown near the top (looks like `Iv23li...`). → `GITHUB_APP_CLIENT_ID`
2. **Client secrets → Generate a new client secret**. It is shown **once**. → `GITHUB_APP_CLIENT_SECRET`
3. **App ID**: the numeric ID in the "About" box. → `GITHUB_APP_ID` (only needed for machine identity)
4. **Private keys → Generate a private key**. A `.pem` file downloads. → `GITHUB_APP_PRIVATE_KEY_FILE` (path to the file)
   (only needed for machine identity). Store it in a vault; never commit it.

## 4. Install the App

App settings → **Install App** → choose the test org/account → **Only select repositories** → pick the test repo.
Users can only reach repositories where the App is installed **and** that they can access themselves.

The **installation id** (needed to register machine clients) is the number at the end of the URL after install:
`https://github.com/settings/installations/12345678` → `12345678`
(org-owned: `https://github.com/organizations/<org>/settings/installations/12345678`).

## 5. Configure `.env`

`.env` sits in the project root and is git-ignored. Fill these in:

| Variable | Value | Secret |
|---|---|---|
| `PUBLIC_BASE_URL` | Your tunnel/host origin, e.g. `https://abc123.ngrok-free.app` | no |
| `GITHUB_APP_CLIENT_ID` | From step 3.1 | no |
| `GITHUB_APP_CLIENT_SECRET` | From step 3.2 | **yes** |
| `JWT_SIGNING_KEY` | Random, 32+ chars (pre-generated for you) | **yes** |
| `STORAGE_FERNET_KEY` | A Fernet key (pre-generated for you) | **yes** |
| `PORT` | `8000` (must match the tunnel) | no |
| `ALLOWED_ORIGINS` | JSON list, e.g. `["https://claude.ai"]` | no |

Optional / later: `REDIS_URL` (required in production), `MCP_OAUTH_CLIENTS`, the `ENABLE_*` flags, and the machine
identity block (`ENABLE_MACHINE_AUTH`, `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_FILE`, `MACHINE_STORE_DIR`).

**Private key: use a file, not the environment.** Save the `.pem` **outside the project folder** (for example
`C:\secrets\acme-app.pem`, or a mounted secret in production) and point to it:
`GITHUB_APP_PRIVATE_KEY_FILE=C:\secrets\acme-app.pem`. The file is read and validated at startup. A missing,
empty, non-RSA or (on Linux/macOS) group/world-readable file stops the server. Setting both the file and
`GITHUB_APP_PRIVATE_KEY` is an error. `*.pem`, `*.key` and `secrets/` are git-ignored as a safety net, and PEM
blocks are redacted from logs.

**One master key instead of two.** `python -m cli.genkey` prints an `APP_MASTER_KEY`. If you set it and omit
`JWT_SIGNING_KEY` and `STORAGE_FERNET_KEY`, both are derived from it with HKDF (explicit values always win).
`python -m cli.genkey --explicit` prints the two separate keys instead.

The server refuses to start (and says which field) if a value is missing, blank, a placeholder, or weak.
Changing `JWT_SIGNING_KEY` or `STORAGE_FERNET_KEY` signs everyone out.

## 6. Run and smoke-test

```
uv run python src/main.py            # or: PYTHONPATH=src uv run python -m main
curl https://<PUBLIC_BASE_URL host>/health                          # {"status":"ok",...}
curl -i -X POST https://<host>/mcp -H 'content-type: application/json' \
     -H 'accept: application/json, text/event-stream' -d '{}'       # 401 + WWW-Authenticate
curl https://<host>/.well-known/oauth-protected-resource/mcp         # "resource" == <host>/mcp exactly
```

## 7. Connect a host

**Claude Code** (pre-registered clients need a fixed callback port):

```
claude mcp add --transport http github https://<host>/mcp
```

Claude Code tries CIMD first. If it can't register, add a pre-registered client to `.env`
(`MCP_OAUTH_CLIENTS=[{"client_id":"claude-code","redirect_uris":["http://localhost:33418/callback"]}]`)
and connect with `--client-id claude-code --callback-port 33418` **(verify)**. Then run `/mcp` in Claude Code and
choose *Authenticate*. A browser opens: connector consent screen → GitHub sign-in → back to Claude Code.

**claude.ai / Desktop**: Settings → Connectors → *Add custom connector* → URL `https://<host>/mcp`.
The callback is `https://claude.ai/api/mcp/auth_callback`, already on the allowlist.

**Gemini CLI / VS Code**: need a pre-registered client and a fixed callback port; see the README.

First tool call to try: `get_me`, then `list_issues` on the test repo.

## 8. Unattended agents (optional, machine identity)

Set `ENABLE_MACHINE_AUTH=true`, `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_FILE`, and `MACHINE_STORE_DIR=.machine-store`
(or `REDIS_URL`), then:

```
python -m cli.admin machine-client create --owner my-team --installation-id <step 4 id> \
       --repo <org>/<repo> --toolset issues --toolset repos
```

The agent POSTs `grant_type=client_credentials` with the printed id and secret to `/oauth/machine-token` and
sends the returned token as `Authorization: Bearer`. The first call mints a GitHub installation token **(verify)**.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| GitHub: "redirect_uri is not associated with this application" | Callback URL differs from `<PUBLIC_BASE_URL>/oauth/github/callback` (tunnel URL changed, trailing slash, `http` vs `https`) |
| Server won't start: `invalid configuration: ...` | Read the field named; blank, placeholder or weak values are rejected on purpose |
| 421 on every request | `Host` header isn't `PUBLIC_BASE_URL`'s host. Tunnel and `PUBLIC_BASE_URL` disagree |
| 403 from a browser-based host | Its origin isn't in `ALLOWED_ORIGINS` |
| Login completes but tool calls say "Sign in again" (401) | The upstream token check failed: look for `github_mcp.auth`/`fastmcp` lines in the log. **(verify)** GitHub App user tokens against FastMCP's verifier |
| Tool says "Not found, or the app has no access to it" | App isn't installed on that repo, or you lack access to it |
| Tool says "Access denied by GitHub" | App lacks the permission for that toolset. Raise it in App settings and approve the change |
| `/oauth/machine-token` 401 | Wrong id/secret, expired or revoked client, or id isn't `mc_` + 16 hex chars |
| Everyone signed out after restart | Memory store with no `REDIS_URL`: sessions don't survive restarts in development |
