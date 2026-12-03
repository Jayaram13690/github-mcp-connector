# Implementation plan (from the current state)

Status date: 3 December 2026. Sizes: S small, M medium, L large.

## Where we are

**Built and verified live against real GitHub**
- User sign-in: CIMD (no dynamic registration), consent screen, GitHub App login, token verification.
- 26 read tools, issue writes with idempotent replay, branch, commit, pull request, merge with approval.
- Protected-branch guard; repository boundary (a private repo outside the installation is invisible).
- Audit trail; no tokens in logs.

**Built, tested only with fakes**
- Machine identity: admin CLI, `/oauth/machine-token`, service keys, installation-token minting.
- `delete_file`, `create_repository`, `fork_repository`, `update_pull_request_branch`, review tools, Actions write tools.
- The omitted-branch default lookup (automated tests only).

**Not built**
- `push_files`, sub-issues, pending reviews, security / discussions / projects / orgs / governance toolsets.
- Rate limits, kill switch, metrics, key rotation, per-user repo allowlist.
- Deployment: Redis, stable domain, secrets manager, Docker build.

## Phases

| # | Phase | Main tasks | Done when | Size |
|---|---|---|---|---|
| 1 | Housekeeping | Push the commits. Delete test branch, `NOTES.md`, merged test change if unwanted | Repo on GitHub; test artifacts gone | S |
| 2 | Key handling (**done**, 3 Dec 2026) | `GITHUB_APP_PRIVATE_KEY_FILE`; PEM redaction in logs; `AppJwtSigner` interface; HKDF-derived subkeys (optional single master key) | New tests pass; no key material in env or logs | S-M |
| 3 | Machine identity live (**done**, 3 Dec 2026) | Key generated outside the repo. Read-only client for `mcp-sandbox`: token, read call, out-of-allowlist refusal, write refusal. Then `issues_write` grant, service key, revoke, expiry, rotation | Every claim confirmed in the audit log | M |
| 4 | Finish live verification (**done 3 Dec 2026**; detail: `docs/PHASE4_PLAN.md`, matrix: `docs/TOOLSET_MATRIX.md`) | Omitted-branch lookup, `delete_file` and `create_repository` approval flows, `update_pull_request_branch`; toolset-to-endpoint compatibility matrix | Matrix written; failures fixed or tools dropped | M |
| 5 | Production foundation | Redis (sessions, approvals, idempotency, registry); stable domain + hosting; secrets manager; Docker build run read-only non-root; separate production App; CI with tests, `pip-audit`, SBOM, `uv lock --check` | Deployed; survives restarts; no secrets in repo/image | L |
| 6 | Controls | Per-user repo/org allowlist; rate limits (IP, user, tenant); kill switch; metrics and alerts; Redis-backed idempotency lock and token throttle; key rotation with key IDs | Load test passes; revocation drill done | L |
| 7 | Tool coverage | Check runs / statuses, labels read, `push_files`, sub-issues, pending reviews, security toolsets with redaction | Each toolset live-tested, flags default off | M each |
| 8 | Hosts and rollout | claude.ai, Gemini CLI, VS Code, Foundry, Strands/AgentCore; docs guides, runbook, threat model; D-tier security review; pilot | Each host verified live; review closed | L |

## Known limits
- Approval is not a human gate: it binds caller, tool and exact arguments, but a host must show the preview to a person.
- Idempotency serialisation and the token-endpoint throttle are per process until Phase 6.
- Destructive toolsets are a global flag, not a per-tenant opt-in.
- GitHub Enterprise Server is unsupported (FastMCP fixes the sign-in hosts).
- User-token signing-key rotation may be limited by FastMCP, which owns that key (confirm in Phase 6).

## Open decisions
1. Production cloud (Azure or AWS): decides secrets manager, KMS and hosting in Phase 5.
2. First audience (you / small team / external): decides how early Phase 6 is needed.
