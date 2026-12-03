# Runbook: human identity and machine identity

Commands are for **Windows PowerShell**, run from the project folder unless stated:

```powershell
cd C:\custom_mcp_connectors\github-mcp-connector
$env:PYTHONPATH = "src"          # once per PowerShell window; needed for every `python -m ...` below
```

`<URL>` below means your public origin, for example `https://commented-informal-pour-reference.trycloudflare.com`.
Never paste secrets, service keys or `.pem` contents into chat, tickets or commits.

Contents: 0 Everything we used, 1 Concepts, 2 One-time setup (2.2 GitHub App: create, install, keys; 2.5 Cloudflare
tunnel), 3 Run the server, 4 Human identity, 5 Machine identity, 6 Operations, 7 Troubleshooting, 8 Security checklist.

---

## 0. Everything we used

| Item | Used for | Install / where |
|---|---|---|
| **Python 3.12+** (we ran 3.13) | The connector | `python --version` |
| **uv** | Dependency management, running everything (`uv run ...`) | `uv --version`; installed under `C:\Users\<you>\.local\bin` |
| **Git** | Version control, pushing to your GitHub account | `git --version` |
| **FastMCP 4.2.6** (pinned) | MCP server, OAuth proxy, Streamable HTTP | Installed by `uv sync` from `pyproject.toml` |
| **GitHub account + a GitHub App** | Sign-in (OAuth) and machine identity (installation tokens) | Section 2.2 |
| **A test repo** (`mcp-sandbox`) | Safe place for write and approval tests | Create it private on GitHub |
| **Cloudflare quick tunnel (`cloudflared`)** | Public HTTPS URL for localhost:8000 | Section 2.5 |
| **Claude Code CLI** | The MCP host we tested with (`claude mcp add`, `/mcp`) | `claude --version` |
| **winget** | Installs `cloudflared` on Windows | Built into Windows 11 |
| **PowerShell** | All commands in this runbook | Windows PowerShell 5.1 works |

Files you create and must keep private: `.env` (project root), the App private key `C:\secrets\acme-app.pem`, and
`.machine-store\` (machine client registry, encrypted). All three are git-ignored.

Values of the current development setup (replace with yours):
App `acme-mcp-connector-dev`, App ID `6036930`, installation id `188514452`, sandbox repo `Jayaram13690/mcp-sandbox`.
`python -m cli.appinfo` prints these for any App (see 2.2).

---

## 1. Concepts in one table

| | Human identity | Machine identity |
|---|---|---|
| Who | A person signing in with GitHub | An unattended agent / service |
| Credential | Browser OAuth (client ID + client secret of the GitHub App) | Client ID + secret (ours) or a service key, plus the App **private key** inside the connector |
| Token on GitHub's side | User token (ghu_), held server-side, encrypted | Installation token (ghs_), minted per client scope, memory only |
| Reach | What the user can reach, within the App installation | Only the repos in the client's allowlist, only its granted toolsets |
| Writes | If the flag and App permission allow | Only if an admin grants a `*_write` toolset. Never destructive tools |
| Audit actor | `user:<github id>` | `machine:client:mc_...` |
| GitHub shows | The user | `<app-name>[bot]` |

One connector serves both at the same time. The caller's credential decides which path is used.

---

## 2. One-time setup

### 2.1 Install and test
```powershell
uv sync
uv run python -m pytest -q                      # ~2 min; all tests should pass (1 skipped on Windows)
```

### 2.2 GitHub App: create, install, keys

The connector needs a **GitHub App** (not an OAuth App, not a personal access token). It gives short-lived user tokens,
per-repository installation and fine-grained permissions. You need the public URL first (2.5), because the App's callback
URL contains it.

#### a) Create the App
GitHub -> your avatar -> **Settings -> Developer settings -> GitHub Apps -> New GitHub App** (for an org-owned App use the
org's settings). Fill in:

| Field | Value |
|---|---|
| GitHub App name | Unique name, for example `acme-mcp-connector-dev` |
| Homepage URL | `<URL>` (informational only) |
| **Redirect URI / Callback URL** | `<URL>/oauth/github/callback`: **exact** match, no trailing slash |
| Allow wildcard matching | **Off** |
| Expire user authorization tokens | **On** (8-hour access tokens, rotating refresh tokens) |
| Request user authorization (OAuth) during installation | **On** |
| Enable Device Flow | Off |
| Redirect on update | Off |
| Setup URL | Unavailable (greyed out because the option above is on): leave empty |
| Webhook -> Active | **Off**; leave Webhook URL and Secret empty |
| Where can this App be installed? | **Only on this account** |

**Permissions.** Grant the minimum for the toolsets you enable. Start read-only, then raise levels only when you turn a
flag on:

| Repository permission | Level | Needed for |
|---|---|---|
| Metadata | Read (mandatory) | Everything |
| Contents | Read, **Read and write** for `ENABLE_REPOS_WRITE` / `ENABLE_REPOS_DESTRUCTIVE` / `ENABLE_PULL_REQUESTS_WRITE` / `_DESTRUCTIVE` (update-branch needs it) | Files, commits, branches, trees |
| Issues | Read, **Read and write** for `ENABLE_ISSUES_WRITE` | Issues, comments, labels |
| Pull requests | Read, **Read and write** for `ENABLE_PULL_REQUESTS_WRITE` / `_DESTRUCTIVE` | PRs, reviews, merge |
| Actions | Read, **Read and write** for `ENABLE_ACTIONS_WRITE` | Workflow runs, jobs, logs |
| **Administration** | **Do not grant** | Nothing we built needs it. It allows repository settings and deletion |

Click **Create GitHub App**.

#### b) Collect the credentials (App settings page)
| Value | Where | Goes to |
|---|---|---|
| **Client ID** (`Iv23li...`) | Top of the page | `GITHUB_APP_CLIENT_ID` |
| **Client secret** | Client secrets -> Generate a new client secret (**shown once**) | `GITHUB_APP_CLIENT_SECRET` |
| **App ID** (a number) | "About" box | `GITHUB_APP_ID` (machine identity) |
| **Private key** (`.pem` download) | Private keys -> Generate a private key | `GITHUB_APP_PRIVATE_KEY_FILE` (see 2.3) |

You can read the App ID back later with `python -m cli.appinfo` (below).

#### c) Install the App on repositories
1. App settings -> **Install App** -> your account -> **Install**.
2. Choose **Only select repositories**, pick the test repo (for example `mcp-sandbox`), click **Install**.
3. GitHub redirects your browser to `<URL>/oauth/github/callback?code=...&installation_id=...&setup_action=install`.
   The connector shows an error page for it ("Invalid or expired authorization transaction"). **This is harmless**: that
   redirect is GitHub's post-install step, not a login started by an MCP client. Do not reuse that link.
4. The **installation id** is the number in the address afterwards:
   `github.com/settings/installations/<installation id>` (org-owned: `github.com/organizations/<org>/settings/installations/<id>`).
   You need it for machine clients.

Reach is limited to installed repos: a **private** repo that is not installed is invisible to the connector (404). Public
repos are readable by any token, but writes still need the installation.

#### d) Look up the facts with one command
```powershell
uv run python -m cli.appinfo
```
It signs a short-lived App JWT with your private key and prints: App name and owner, **App ID**, the key's **SHA-256
fingerprint** (compare it with the one GitHub shows under Private keys), the App's **permissions**, and every
**installation id** with its account and repository selection. It prints no secrets. Needs `GITHUB_APP_CLIENT_ID` and
`GITHUB_APP_PRIVATE_KEY_FILE` in `.env`.

#### e) Change the installation later
| Task | Where |
|---|---|
| Add or remove repos | `github.com/settings/installations` -> **Configure** -> Repository access -> Save. Takes effect on the next call |
| Raise or lower a permission | App settings -> Permissions & events -> change -> Save. Then **accept the change** on the installation page (GitHub shows a banner or "Review request"). Humans sign in again afterwards |
| Suspend or uninstall | Same Configure page. Machine clients and users on that installation stop working |
| Rotate the Client secret | App settings -> Client secrets: generate a new one, update `.env`, restart, delete the old one |
| Rotate the private key | App settings -> Private keys: generate a **second** key, switch `GITHUB_APP_PRIVATE_KEY_FILE`, restart, test, then delete the old key |
| See who authorized the App | Your GitHub Settings -> Applications -> **Authorized GitHub Apps** (revoke here to cut a user off) |

#### f) Checks after setup
```powershell
uv run python -m cli.appinfo                     # App ID, permissions, installation id, fingerprint
```
Then sign in from Claude Code (4.1) and run `whoami`.

### 2.3 Secrets
```powershell
uv run python -m cli.genkey                     # prints APP_MASTER_KEY=...  (JWT + storage keys are derived from it)
uv run python -m cli.genkey --explicit          # or: separate JWT_SIGNING_KEY and STORAGE_FERNET_KEY
```
Private key (machine identity only):
```powershell
New-Item -ItemType Directory -Force C:\secrets | Out-Null
icacls C:\secrets /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F"      # only your account
Move-Item "$env:USERPROFILE\Downloads\<your-app>.private-key.pem" C:\secrets\acme-app.pem
```

### 2.4 `.env` (project root, git-ignored)
| Variable | Value |
|---|---|
| `PUBLIC_BASE_URL` | `<URL>` (origin only, no path, no trailing slash) |
| `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_CLIENT_SECRET` | From the App page |
| `APP_MASTER_KEY` **or** `JWT_SIGNING_KEY` + `STORAGE_FERNET_KEY` | From `cli.genkey` |
| `ALLOWED_ORIGINS` | `["https://claude.ai"]` |
| `PROTECTED_BRANCHES` | `["main","master"]` (`[]` turns the guard off) |
| `ENABLE_ISSUES_WRITE`, `ENABLE_REPOS_WRITE`, `ENABLE_PULL_REQUESTS_WRITE`, ... | `true` to turn a toolset on (default off) |
| `ENABLE_UNVERIFIED_TOOLS` | `false`. `true` also registers `fork_repository` and `create_repository` (never exercised against real GitHub) |
| `LOG_GITHUB_CALLS` | `false`. `true` logs method, path, status and GitHub's required-permission header for every GitHub call (no tokens or bodies) |
| Machine identity: `ENABLE_MACHINE_AUTH=true`, `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_FILE=C:/secrets/acme-app.pem`, `MACHINE_STORE_DIR=.machine-store` | See section 5 |

Use forward slashes in the key path. Production also needs `REDIS_URL` instead of `MACHINE_STORE_DIR`.

### 2.5 Public URL for development: Cloudflare tunnel

**What it is.** `cloudflared` is only a pipe. It forwards requests that reach a public HTTPS address to
`localhost:8000`, where **our connector** runs. It has no OAuth logic and is not part of our code. The connector's own calls
to GitHub go straight out and never use the tunnel: the tunnel carries only **inbound** traffic.

**Why we use one.** GitHub's sign-in redirect and Claude (claude.ai, cloud agents, Foundry, Strands) need a reachable HTTPS
address. For Claude Code on the *same* machine, `http://localhost:8000` would also work (not tested here).

```
Browser / Claude  ->  https://<random>.trycloudflare.com  ->  Cloudflare  ->  cloudflared (your PC)  ->  localhost:8000 (our app)
```

#### Quick tunnel (what we used; no account needed)
```powershell
winget install --id Cloudflare.cloudflared      # once. Then open a NEW terminal so PATH refreshes
cloudflared tunnel --url http://localhost:8000
```
After a few seconds it prints a box with `https://<random-words>.trycloudflare.com`. That is `<URL>`.

- **Keep that window open.** Closing it (or Ctrl+C) ends the tunnel.
- **Start the connector on port 8000** (section 3). Until it runs, the URL shows **502 Bad gateway** ("Unable to reach the origin
  service ... connection refused" in the cloudflared window).
- **Check from outside:** `Invoke-RestMethod <URL>/health` should return `status: ok`.
- **The URL is new every time you start the tunnel.** See 6.4 for the update checklist (`.env`, GitHub App callback URL, Claude
  Code entries).
- Limits: Cloudflare gives no uptime guarantee to account-less tunnels, and it terminates TLS, so it can see traffic in transit
  (including tokens). Fine for development, **not for production**.

#### Stable URL options (not used here, for when the changing URL gets annoying)
| Option | Outline | Status |
|---|---|---|
| **Named Cloudflare tunnel** (free Cloudflare account + a domain on Cloudflare) | `cloudflared tunnel login`, then `cloudflared tunnel create <name>`, `cloudflared tunnel route dns <name> mcp.<your-domain>`, a `config.yml` whose ingress points `mcp.<your-domain>` at `http://localhost:8000`, then `cloudflared tunnel run <name>` | Not tested here |
| **ngrok** (free account, authtoken, optionally a reserved domain) | `winget install --id Ngrok.Ngrok`, `ngrok config add-authtoken <token>`, `ngrok http 8000` | Not tested here |
| **Localhost only** (Claude Code on the same PC) | `PUBLIC_BASE_URL=http://localhost:8000`, App callback `http://localhost:8000/oauth/github/callback` | Not tested here. Does not work for claude.ai or cloud agents |
| **Production** | Your own host with a real domain and TLS certificate (reverse proxy or load balancer in front of the container), no quick tunnel | Phase 5 |

#### Related settings
`PUBLIC_BASE_URL` must equal the tunnel origin exactly (the server checks the `Host` header against it, and OAuth metadata and the
callback are built from it). A wrong value gives `421` or a GitHub "redirect_uri is not associated" error.

---

## 3. Run the server

```powershell
# start (foreground; Ctrl+C stops it)
uv run python -m main

# start with a log file you can search
uv run python -m main *> server.log

# is it up?
Invoke-RestMethod http://localhost:8000/health                  # {status: ok, version: ...}
Invoke-RestMethod <URL>/health                                  # same, through the tunnel

# who is listening on port 8000? (to stop a copy started elsewhere)
Get-NetTCPConnection -LocalPort 8000 -State Listen | Select-Object OwningProcess
Stop-Process -Id <pid> -Force

# restart after ANY change to .env or code: stop, then start again
```
A restart clears in-memory sessions (no `REDIS_URL`), so **every human must sign in again**. Machine clients are
stored on disk and are not affected.

Audit trail (one JSON line per tool call):
```powershell
Get-Content server.log -Wait | Select-String "github_mcp.audit"
```
Fields: `actor`, `tenant`, `toolset`, `tool`, `risk` (R/W/D), `outcome`, `args_hash`. Outcomes: `ok`, `replay`,
`denied`, `denied:protected_branch`, `denied:caller_not_supported`, `approval_requested`, `error:<status>`.

---

## 4. Human identity

### 4.1 Connect Claude Code
```powershell
claude mcp add --transport http github <URL>/mcp
claude                                           # then inside Claude Code:  /mcp  ->  github  ->  Authenticate
```
Browser sequence: connector consent page (**Authorize**) -> GitHub (**Authorize**) -> "Authentication successful".
Claude Code registers itself through CIMD; no client ID is needed.

### 4.2 Verify
```powershell
claude mcp list                                  # github: connected
```
In Claude Code: `Call whoami` (expect `type: user` and your login), `Call get_me`, `List open issues in <owner>/<repo>`.

### 4.3 Sign in again
Required after every server restart, and after you change the App's permissions: `/mcp` -> `github` -> `Authenticate`.

### 4.4 Change what humans can do
1. GitHub: App settings -> Permissions & events -> raise the permission (for example Issues: **Read and write**) -> Save.
2. GitHub: `github.com/settings/installations` -> Configure -> **accept the new permissions**.
3. `.env`: set the matching flag (for example `ENABLE_ISSUES_WRITE=true`). Restart the server.
4. Sign in again (4.3) so the new token carries the permission.

| Flag | Needs App permission |
|---|---|
| `ENABLE_ISSUES_WRITE` | Issues: write |
| `ENABLE_REPOS_WRITE`, `ENABLE_REPOS_DESTRUCTIVE` | Contents: write |
| `ENABLE_PULL_REQUESTS_WRITE`, `ENABLE_PULL_REQUESTS_DESTRUCTIVE` | Pull requests: write |
| `ENABLE_ACTIONS_WRITE` | Actions: write |

Reach is limited to repos where the App is installed: `github.com/settings/installations` -> Configure -> Repository access.

### 4.5 Destructive tools (merge, delete file, create repository)
Two steps: the first call returns an approval preview and changes nothing; the second call, with the `approval_id`,
executes. The approval is single use, expires after 5 minutes, and is bound to the caller, tool and exact arguments.
Claude Code shows you the preview and waits. Confirm only what you read.

### 4.6 Remove access
```powershell
claude mcp remove github
```
Also revoke the grant on GitHub: Settings -> Applications -> **Authorized GitHub Apps** -> the App -> **Revoke**. The connector's session
for you ends at the next restart (or when the token expires).

### 4.7 Hosts without CIMD (Gemini CLI, VS Code; unverified)
Add a pre-registered client to `.env`, then restart:
```
MCP_OAUTH_CLIENTS=[{"client_id":"my-host","redirect_uris":["http://localhost:33418/callback"]}]
```
and connect that host with the same client ID and callback port.

---

## 5. Machine identity

### 5.1 Enable (once)
`.env`: `ENABLE_MACHINE_AUTH=true`, `GITHUB_APP_ID=<number>`, `GITHUB_APP_PRIVATE_KEY_FILE=C:/secrets/acme-app.pem`,
`MACHINE_STORE_DIR=.machine-store`. Restart. The server refuses to start if the key file is missing, unreadable or not RSA.

Find the **installation id**: the number at the end of `github.com/settings/installations/<id>` after clicking Configure.

### 5.2 Admin CLI (all commands)
```powershell
# create a client. Read-only toolsets by default. Prints client_id and a secret ONCE.
uv run python -m cli.admin machine-client create --owner <team> --installation-id <id> --repo <owner>/<repo> [--repo <owner>/<repo2>] [--toolset ...] [--days 90]

# create with write access (list the read toolsets too, or the client cannot read)
uv run python -m cli.admin machine-client create --owner <team> --installation-id <id> --repo <owner>/<repo> `
    --toolset context --toolset repos --toolset git --toolset issues --toolset pull_requests --toolset actions --toolset issues_write

uv run python -m cli.admin machine-client list
uv run python -m cli.admin machine-client rotate <client_id>              # new secret; old one stops working
uv run python -m cli.admin machine-client revoke <client_id>              # tokens, secret and service keys die at once

# change a client in place; applies on its next request, even to tokens already issued
uv run python -m cli.admin machine-client update <client_id> --add-repo <owner>/<repo>
uv run python -m cli.admin machine-client update <client_id> --remove-repo <owner>/<repo>
uv run python -m cli.admin machine-client update <client_id> --repo <owner>/<repo>            # replace the whole list
uv run python -m cli.admin machine-client update <client_id> --add-toolset issues_write
uv run python -m cli.admin machine-client update <client_id> --remove-toolset issues_write
uv run python -m cli.admin machine-client update <client_id> --toolset issues --toolset repos # replace all toolsets
uv run python -m cli.admin machine-client update <client_id> --disable                        # block without deleting
uv run python -m cli.admin machine-client update <client_id> --enable

# service keys: a static bearer for hosts that cannot do OAuth (for example Foundry connections)
uv run python -m cli.admin service-key create --client-id <client_id> [--days 90]     # prints ghmcp_sk_<id>.<secret> ONCE
uv run python -m cli.admin service-key revoke <key_id>                                # <key_id> = text between ghmcp_sk_ and the dot
```
Rules: every repo in one client must share an owner (one installation); at most 90 days lifetime; destructive toolsets
cannot be granted; the allowlist cannot be empty.

### 5.3 Get a token and call the connector (PowerShell)
```powershell
# 1) token (valid 15 minutes). Use your client's id and secret.
$tok = Invoke-RestMethod -Method Post -Uri http://localhost:8000/oauth/machine-token `
         -Body @{grant_type="client_credentials"; client_id="<client_id>"; client_secret="<secret>"}

# 2) helper: call any MCP method (the reply is server-sent events; take the data: line)
function Invoke-Mcp($method, $params, $bearer, $base = "http://localhost:8000") {
  $h = @{Authorization="Bearer $bearer"; Accept="application/json, text/event-stream"}
  $body = @{jsonrpc="2.0"; id=1; method=$method; params=$params} | ConvertTo-Json -Depth 10 -Compress
  $r = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$base/mcp" -Headers $h -ContentType "application/json" -Body $body
  $line = @($r.Content -split "`n" | Where-Object { $_ -like "data:*" })[0]
  $line.Substring(5).Trim() | ConvertFrom-Json
}

# 3) use it
(Invoke-Mcp "tools/list" @{} $tok.access_token).result.tools.name
(Invoke-Mcp "tools/call" @{name="whoami"; arguments=@{}} $tok.access_token).result.structuredContent
(Invoke-Mcp "tools/call" @{name="get_file_contents"; arguments=@{owner="<owner>"; repo="<repo>"; path="README.md"}} $tok.access_token).result.structuredContent
```
HTTP Basic also works for the token request: `-Headers @{Authorization="Basic " + [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("<id>:<secret>"))}`.
Use the **service key** the same way: pass it as `$bearer` instead of `$tok.access_token`.

The token endpoint is `/oauth/machine-token`. It is **not** the `/token` endpoint in the OAuth metadata (that one serves
interactive clients). Agent frameworks must be configured with `/oauth/machine-token` explicitly.

### 5.4 Use a service key from Claude Code (static header; no sign-in)
```powershell
claude mcp add --transport http github-agent <URL>/mcp --header "Authorization: Bearer <service key>"
claude mcp list                                   # github-agent: connected
```
In Claude Code: `Using github-agent, call whoami` (expect `type: machine` and the allowed repos). Keep `github` (human) and
`github-agent` (machine) as separate entries. Remove: `claude mcp remove github-agent`.

### 5.5 Day-2 tasks
| Task | Command |
|---|---|
| Give an agent another repo | `update <id> --add-repo <owner>/<repo>` (no new key, no restart) |
| Let an agent write issues | `update <id> --add-toolset issues_write` (needs `ENABLE_ISSUES_WRITE=true` and App Issues: write) |
| Pause an agent | `update <id> --disable`, later `--enable` |
| Rotate its secret | `rotate <id>`, then update the agent's config |
| Rotate a service key | create a new key, switch the host to it, then `service-key revoke <old key_id>` |
| Decommission | `revoke <id>` (also kills its service keys) |

Agents see only tools that work for them: no `get_me`, `get_teams` or `get_team_members` (user-only), and no tool outside
their granted toolsets.

### 5.6 Verify that machine identity is really in use
1. `whoami` returns `type: machine` and the client id.
2. Audit lines show `machine:client:mc_...`.
3. Issues or comments created by it show the author `<app-name>[bot]` on GitHub.
4. App settings -> Private keys shows the key as recently used.
5. A repo outside the allowlist is refused with "repository not in allowlist".

---

## 6. Operations

### 6.1 Toolset flags
Edit `.env`, restart, and (for humans) sign in again. Read toolsets are on by default; `*_WRITE` and `*_DESTRUCTIVE` are off.
A disabled toolset is not registered, so its tools cannot be seen or called. A tool the caller's policy denies is hidden.

### 6.2 Protected branches
`PROTECTED_BRANCHES=["main","master","release/*"]`. The connector refuses commits, file deletes and new branches named like
a protected branch, including a commit with no branch given when the repo's default branch is protected. Merging a pull
request into a protected branch is allowed, but needs approval.

### 6.3 Rotating secrets
| Secret | Where it comes from | Effect of changing it | Steps |
|---|---|---|---|
| `GITHUB_APP_CLIENT_SECRET` | GitHub (Client secrets) | Humans must sign in again | Generate a new secret on the App page, update `.env`, restart, delete the old secret on GitHub |
| App private key (`.pem`) | GitHub (Private keys) | None for users; machine tokens re-mint | Generate a **second** key, save it, point `GITHUB_APP_PRIVATE_KEY_FILE` at it, restart, test, then delete the old key on GitHub |
| `JWT_SIGNING_KEY` / `APP_MASTER_KEY` | You | **Everyone** must re-authenticate; machine tokens (15 min) re-issued | Generate with `cli.genkey`, update `.env`, restart |
| `STORAGE_FERNET_KEY` / `APP_MASTER_KEY` | You | Stored sessions and the machine registry become **unreadable** | Plan it: re-create machine clients afterwards. Rotation support is on the roadmap |
| Machine client secret | You | That client only | `machine-client rotate <id>` |

### 6.4 The tunnel URL changed (quick tunnels change on every restart)
1. Copy the new `https://....trycloudflare.com` origin.
2. `.env`: `PUBLIC_BASE_URL=<new URL>`.
3. GitHub App settings: update the **Callback URL** (and Homepage URL) to `<new URL>/oauth/github/callback`.
4. Restart the server.
5. Humans: `claude mcp remove github`, `claude mcp add --transport http github <new URL>/mcp`, then authenticate.
6. Machine agents: update the URL (and the `github-agent` entry); the clients and keys stay valid.

### 6.5 Back up and clean up
- `.machine-store/` holds the machine registry, encrypted with the storage key. Back it up together with the key; never commit it.
- Test data: the connector has no delete-branch or delete-repository tool. Remove test branches and repos on GitHub.

### 6.6 Tests and commits
```powershell
uv run python -m pytest -q
git status --short                                   # `.env`, `*.pem`, `secrets/`, `.machine-store/` must NOT appear
git ls-files | Select-String "\.env|\.pem|machine-store"      # only .env.example
git add <files>; git commit -m "<message>"; git push
```

---

## 7. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Server will not start: `invalid configuration` | Read the field named. Blank, placeholder or weak values are rejected on purpose |
| Tunnel URL shows **502** | The connector is not running. Start it (section 3) |
| Consent page: **Forbidden Origin** | A browser sent `Origin: null`. The connector sends `Referrer-Policy: same-origin` to avoid this; make sure you run the current code |
| **Invalid or expired authorization transaction** | You opened an old callback link (for example GitHub's post-install redirect). Start from Claude Code: `/mcp` -> Authenticate |
| GitHub: redirect_uri is not associated with this application | Callback URL differs from `<PUBLIC_BASE_URL>/oauth/github/callback` (tunnel changed, trailing slash, http vs https) |
| **421** on requests | The `Host` header is not `PUBLIC_BASE_URL`'s host |
| **401** after a restart | Sessions were cleared. Sign in again (human). Machine tokens: request a new one |
| `/oauth/machine-token` 401 | Wrong id/secret, expired, disabled or revoked client, or the id is not `mc_` + 16 hex characters |
| "Unknown tool" | The toolset flag is off, the caller was not granted it, or the tool is user-only and the caller is a machine. Check `whoami` |
| Tool list is stale in Claude Code | Reconnect: `/mcp`, or restart `claude` |
| "Not found, or the app has no access to it" | Repo does not exist, or the App is not installed on it (private repos), or you mistyped the name |
| "Access denied by GitHub" | The App lacks the permission, or the change was not accepted on the installation. Raise it, accept it, sign in again |
| "Branch 'x' is protected by connector policy" | Working as designed. Use a feature branch, then open a pull request |
| "repository not in allowlist" | The machine client does not include that repo. `machine-client update <id> --add-repo ...` |
| "idempotency key was already used with different arguments" | A write tool was retried with the same key but different input. Use a new key |
| `update : The term 'update' is not recognized` | You ran only part of the command. Use the full `uv run python -m cli.admin machine-client update ...` |
| `cli.appinfo`: GitHub rejected the App JWT (401) | Wrong `GITHUB_APP_CLIENT_ID`, or the private key file is not the one for this App. Compare the fingerprint with GitHub -> Private keys |
| Tunnel URL gives no response or "Non-existent domain" although `cloudflared` is still running | Cloudflare removed the account-less tunnel hostname (no uptime guarantee). Start a new tunnel, then follow 6.4 (new `PUBLIC_BASE_URL`, App callback URL, restart, re-add Claude Code entries) |
| `cloudflared` is not recognized | Not installed, or the terminal was opened before install. Run the winget command, then open a **new** terminal |
| `pytest.exe` blocked by Application Control | Run `uv run python -m pytest` instead |
| `python -m cli.admin` cannot import | `$env:PYTHONPATH = "src"` is not set in this window |

---

## 8. Security checklist
- [ ] `.env`, `*.pem`, `secrets/`, `.machine-store/` are git-ignored and never pasted anywhere.
- [ ] The `.pem` lives outside the project, in a folder only your account can open.
- [ ] The App has **no Administration permission** (`python -m cli.appinfo` shows the App's permissions).
- [ ] Write and destructive flags are on only where needed, and the App's permissions match.
- [ ] The App is installed only on the repos you intend, and a sandbox repo is used for testing.
- [ ] Machine clients are read-only by default, have the smallest repo list, and expire within 90 days.
- [ ] Revoke test clients and service keys when finished; remove test entries from Claude Code.
- [ ] Destructive approvals are read before confirming.
- [ ] For production: Redis, a stable domain with your own TLS, a secrets manager for every secret above, and a separate production App.
