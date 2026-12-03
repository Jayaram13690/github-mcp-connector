# Production implementation plan and decision options

Status date: 3 December 2026. Audience: engineering, security, platform and the approver.
Scope: take the GitHub MCP Connector from a verified development build to a production service.
Sizes are relative effort (S, M, L), not calendar time. Dates need a team size and a start date.

## 1. Where we stand

| Area | State | Evidence |
|---|---|---|
| Authentication, both paths | Built, verified live | Human sign-in (GitHub App OAuth, CIMD, PKCE); machine identity (client credentials, service keys, installation tokens) |
| Tools | 46 defined, 44 registered by default; per-caller support recorded | `docs/TOOLSET_MATRIX.md`, probe results for user (42/46 tools) and machine paths |
| Safety controls | Built, verified live | Idempotency, two-step approval, protected branches, per-caller visibility, audit records, secret redaction |
| Quality | 516 tests pass | Unit, integration, security, matrix lock-in |
| Production foundation | **Not started** | Runs as one process behind a free tunnel; in-memory sessions; no Redis test; Docker image never built; no CI; no metrics |

Known production gaps carried from earlier phases: idempotency lock and token-endpoint throttle are per process; FastMCP's token
refresh lock is in-process (two replicas refreshing the same rotating GitHub refresh token can invalidate each other); no rate
limits or kill switch; destructive opt-in is global; approval is not a human gate by itself; no per-user repository allowlist.

## 2. Decision A: permission model

GitHub permissions are **categories** (Issues, Contents, Pull requests, Actions), not tools. The App's permissions are a ceiling the
connector can go below, never above. For machine identity GitHub enforces the narrowing (the installation token is requested with
only the permissions the client's toolsets need). For people, the user token carries the App's permissions, so only the connector
restricts them unless the App itself lacks the permission.

| Option | Description | Widen later | Read-only enforced by | Effect of a policy bug | Effect of a leaked App key | Fit |
|---|---|---|---|---|---|---|
| **A** High ceiling, connector is the dial | One App with all write permissions; connector decides | Config only | GitHub for machines; connector only for people | A person can write | Write tokens on every installed repo | Development |
| **B** Minimum-permission single App | One App with read-only plus **only the write categories actually needed** | GitHub change, acceptance, re-sign-in | GitHub for everyone, for every category not raised | Refused for categories not raised | Limited to the raised categories | **Production when writes are few and low-impact** |
| **C** Two Apps (read and read-write) | `app-ro` for reads, `app-rw` (installed on fewer repos) for writes; two deployments or two providers | Register against the other App | GitHub, by App | Refused on the read path | Read-only, or write on a small installation | Production when writes are broad or high-impact |

**Recommendation: B, with per-tool enablement, and C as the planned upgrade.**
- Production starts with `app-ro` read-only. Rollout follows the original plan: read for everyone, then a pilot, then the **specific
  write categories** approved for the pilot, then destructive tools per tenant.
- Use B while writes are limited to low-impact categories (Issues, perhaps Pull requests comments and reviews). Move to C when approved
  writes include **Contents** (commits, branches, file deletes), **Actions**, or merges, or when writes must be limited to fewer
  repositories than reads. C can be done with **two deployments of the same code** (different App credentials and flags); a single
  deployment serving two Apps would need real code because FastMCP's OAuth proxy handles one upstream sign-in.
- A (high ceiling) remains the **development** App only. Production Apps are separate, organisation-owned, with their own keys.

### 2.1 Tool-level control (needed by B)
GitHub cannot allow one tool inside a category. The connector enables at **toolset** level today (for example `ENABLE_ISSUES_WRITE`
enables four tools). Production needs a finer switch:
- `ENABLED_TOOLS` / `DISABLED_TOOLS` allowlist or denylist on top of toolset flags.
- Per-tool grants for machine clients (`machine-client update <id> --add-tool <name>`), alongside toolset grants.
- A `doctor` command that reads the App's real permissions from GitHub and prints, per toolset and tool, whether it is registered,
  who may use it, and whether the App permission allows it; plus a start-up warning when a flag is on but the App lacks the permission.

## 3. Other decisions

| # | Decision | Options | Recommendation | Why |
|---|---|---|---|---|
| D1 | Cloud and hosting | Azure or AWS; managed container service vs Kubernetes | **Managed container service** on the chosen cloud (Azure Container Apps or AWS ECS/Fargate) | Stateless service, small team, rolling updates and autoscaling without cluster operations |
| D2 | Shared state | Redis only; Redis plus PostgreSQL for the machine registry and audit | **Managed Redis (TLS, AUTH, persistence)** first; revisit PostgreSQL if registry or audit queries outgrow it | Matches the design; fewer moving parts |
| D3 | Signing-key custody | Key file from secrets manager; sign in KMS/Key Vault | **Secrets-manager file** at launch; **KMS signer** as hardening (the `AppJwtSigner` seam exists) | Fast to ship; upgrade without touching callers |
| D4 | Tenancy | Single tenant per deployment; shared multi-tenant | **Single tenant first**, tenant-keyed data kept | Internal org first; plan says multi-tenant-ready |
| D5 | Environments | dev, staging, prod | Three environments, **a separate GitHub App and keys per environment** | A dev key can never reach production repos |
| D6 | Audit sink | Stdout only; separate write-once sink | **Structured stdout collected into the platform log service plus an immutable audit store** with retention set by compliance | Audit is a control, not a debug log |
| D7 | Human write approval | Host-prompted only; server-enforced via MCP elicitation | **Host-prompted now**; evaluate elicitation (needs stateful sessions) before enabling destructive tools broadly | Be explicit about the limit |
| D8 | Registry administration | CLI on a bastion; internal admin API with SSO | **CLI first**, admin API later if many agents | Avoid a new attack surface early |

## 4. Target production architecture

```
 Hosts / agents --HTTPS--> WAF / ingress (TLS, rate limit, allow Claude's range)
                                   |
                       N replicas of the connector (stateless, non-root, read-only filesystem)
                          |                 |                  |
                 Redis (TLS, AUTH,    Secrets manager     Logs / metrics / traces
                 persistence; HA)     (keys, secrets)     (SIEM, alerts, audit store)
                          |
                 egress allowlist: api.github.com, github.com only
```
Properties: stateless replicas behind a load balancer (no sticky sessions); every secret from the secrets manager; egress restricted to
GitHub; readiness fails closed if Redis is unavailable; the GitHub circuit breaker protects against upstream failure.

Failure behaviour (to be proven by tests): Redis down, readiness fails and traffic drains, no unauthenticated access; GitHub down, tool
errors and breaker opens with no unbounded retries; App suspended or uninstalled, clear error naming reinstall; certificate expiry, alert
before expiry; key compromise, runbook with rotation and revocation steps.

## 5. Workstreams and phases

Phases are ordered by dependency. Each ends with a **gate**: a review against exit criteria before the next phase starts.

| Phase | Goal | Key deliverables | Exit criteria (gate) | Size |
|---|---|---|---|---|
| **P0 Decisions and access** | Unblock everything | Cloud chosen; domain and certificate owner; org-owned production App owner; security reviewer named; write-tool list approved; compliance and retention requirements | Written decisions D1-D8 and Decision A | S |
| **P1 Permission model** | Make capability explicit and narrow | `ENABLED_TOOLS`/`DISABLED_TOOLS`; per-tool machine grants; `doctor`; start-up check of flags against live App permissions; lock-in tests extended; docs | `doctor` output matches the live App; tests fail on drift | M |
| **P2 Shared state and HA** | Safe with more than one replica | Redis integration tests against a real Redis; **atomic idempotency (SET NX) and approval consume (GETDEL)**; cross-replica refresh-lock verification or a Redis-lock wrapper; Redis-backed token-endpoint throttle; readiness; failure-mode tests | Two replicas pass concurrent-write, concurrent-refresh and restart tests; no duplicate write; Redis outage fails closed | L |
| **P3 Platform and delivery** | Deployable, repeatable, hardened | Infrastructure as code for the chosen cloud; container image built and run non-root, read-only, capabilities dropped; digest-pinned base; secrets injection; ingress, TLS, WAF; separate prod App and keys; CI/CD (tests, `pip-audit`, SBOM, image scan and signing, lockfile check); config per environment; rollback procedure | Staging deploys from CI; prod deploy is one reviewed change; secrets absent from repo and image; rollback tested | L |
| **P4 Controls and observability** | Operable and abuse-resistant | Rate limits per IP, user and tenant; GitHub budget tracking from rate-limit headers; kill switch for toolset, tenant or client without redeploy; metrics (auth failures, refresh failures, tool latency and errors, GitHub 4xx/5xx/429, active sessions); dashboards; alerts; trace and request IDs end to end; audit export with retention; per-tenant destructive opt-in | Alerts fire in a test; kill switch tested in staging; dashboards reviewed by on-call | L |
| **P5 Security assurance** | Independent confidence | Threat model document; security review of write and destructive tools; MCP-specific test pass (tool poisoning and rug-pull diff check, prompt injection, SSRF, redirect abuse); external penetration test or equivalent; secret and key rotation drills; key-compromise drill; load and soak test; DR drill | Review closed with no open high findings; drills documented | M-L |
| **P6 Hosts, pilot and rollout** | Real users | Verify claude.ai, Gemini CLI, VS Code, Azure AI Foundry, AWS Strands/AgentCore with per-host guides; pilot (read-only first, then approved writes); success metrics; support process | Each in-scope host verified live; pilot two weeks with no high-severity findings | L |
| **P7 General availability and operations** | Sustain | On-call and escalation; SLO reporting; quarterly review of machine clients and permissions; dependency update cadence; cost tracking | Runbook dry run passed; first SLO report | M |
| **Backlog (parallel after P2)** | Coverage | Check runs/statuses, labels read, `push_files`, sub-issues, pending reviews, security toolsets with redaction. Each: probe both paths, update matrix, flag off by default | Per toolset: matrix row complete, tests green | M each |

**Critical path:** P0, P1, P2, P3, then P4 and P5 in parallel, then P6, P7. P1 can start immediately. The backlog never blocks the path.

## 6. Production readiness gate (go-live checklist)

- [ ] Production App is organisation-owned, separate from dev, with minimum permissions and a documented owner.
- [ ] All secrets in a secrets manager; none in repo, image, or logs (tested); key rotation procedure rehearsed.
- [ ] Redis with TLS, AUTH and persistence; failure modes tested; multi-replica tests green.
- [ ] CI runs tests, dependency audit, SBOM and image scan; image signed; deploys reproducible; rollback tested.
- [ ] Rate limits, quotas and kill switch live; alerts routed to on-call.
- [ ] Audit records exported to a retained store; write and destructive calls traceable to an actor.
- [ ] Threat model reviewed; write and destructive tools security-reviewed; penetration test findings closed.
- [ ] Per-host guides tested live; runbook drills done (revocation, key compromise, GitHub outage, Redis loss).
- [ ] SLOs defined and dashboards in place.
- [ ] Rollout configuration is read-only at GitHub level for the first user group.

## 7. Proposed service objectives (to confirm with stakeholders)

| Objective | Initial target |
|---|---|
| Availability | 99.5% monthly at launch, 99.9% after a stable quarter |
| Added server latency (excluding GitHub) | p95 under 1 s; end-to-end tool call under the 10 s host limit |
| Sign-in success after a restart or deploy | No user forced to re-authenticate by a rolling deploy (needs Redis) |
| Audit completeness | 100% of write and destructive calls recorded |
| Revocation | Machine client revoked within seconds, verified by test |

## 8. Top risks

| Risk | Impact | Mitigation | Owner phase |
|---|---|---|---|
| Rotating refresh tokens and an in-process lock across replicas | Users forced to sign in again | Redis lock or verified library behaviour; concurrent-refresh test | P2 |
| Library owns user-token signing key and OAuth store (FastMCP) | Limited rotation and per-tenant keys | Pin version; spike key rotation; wrapper if needed | P2/P5 |
| App private key compromise | Token minting on all installations | Minimum permissions (Option B/C), KMS signer, separate prod App, rotation drill, minting alerts | P3/P5 |
| Prompt injection through repository text | Model manipulation | Untrusted marking, size caps, read-first rollout, approvals, protected branches; residual risk accepted and documented | P5 |
| Approval is not a human gate | Unseen destructive action | Host prompts, per-tenant opt-in, evaluate elicitation | P4/P5 |
| GitHub rate limits and secondary limits | Throttled agents | Budget tracking, per-tenant limits, backoff, caching | P4 |
| Host support varies (CIMD, static client IDs) | Some hosts cannot connect | Pre-registered clients, verified matrix | P6 |
| Scope creep in tools | Delays | Backlog behind the critical path | all |
| Single maintainer knowledge | Bus factor | Runbook drills, documented decisions, second engineer shadowing | P7 |

## 9. Inputs needed to turn this into a dated plan

1. Cloud choice (D1) and who owns the account.
2. Production hostname and certificate owner.
3. The exact write tools required (drives Option B versus C).
4. Number of users and agents in the pilot and at GA.
5. Compliance, data-residency and audit-retention requirements.
6. Team size and roles for platform, security review and on-call.
