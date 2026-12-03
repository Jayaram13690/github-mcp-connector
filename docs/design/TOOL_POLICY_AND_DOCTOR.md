# Design: per-tool allowlist and the `doctor` command

Status: design for approval, 3 December 2026. Nothing here is built yet.
Belongs to Phase P1 of `docs/PRODUCTION_PLAN.md` (permission model, Option B with per-tool enablement).

## 1. Problem

Today a tool is available when two things agree: the GitHub App permission for its category, and the connector flag for its **toolset**.
That leaves four gaps for a production deployment:

1. **No tool-level switch.** `ENABLE_ISSUES_WRITE` enables four tools at once; GitHub cannot allow one tool inside a category either.
2. **No separate control for people.** Flags apply to every signed-in person. Machine clients have per-client grants; humans have nothing.
3. **No single view of "what can actually happen".** The answer is spread over GitHub, `.env`, client grants and code.
4. **No drift detection.** Nothing notices a flag that GitHub will refuse, an unaccepted permission change, or an over-broad App.

## 2. Goals and non-goals

Goals: one clear rule for "who can use which tool"; read-only by default; narrow a category down to individual tools; same concept for
people and machines; fail closed on mistakes; make the effective result inspectable and checkable in CI.

Non-goals: per-person roles or groups (Phase P4, per-user allowlist); changing the GitHub App's permissions (not possible from code);
hot reload without restart (the P4 kill switch covers runtime disabling); per-tool GitHub permissions (GitHub has categories only).

## 3. The rule (this is the part that removes the ambiguity)

A tool is usable by a caller **only if every line below allows it**. The first three are about the server, the next two about the
identity, the last two about GitHub and safety.

| # | Check | Source of truth | Applies to |
|---|---|---|---|
| 1 | **Registered**: toolset flag on, and selected by `ENABLED_TOOLS` (if set), and not in `DISABLED_TOOLS`, and verified (or `ENABLE_UNVERIFIED_TOOLS`) | `.env` | everyone |
| 2 | **Supported**: the caller type is in the tool's `callers` | code (matrix-locked) | everyone |
| 3 | **Identity ceiling**: tool is selected by `HUMAN_TOOLS` (people) or `MACHINE_TOOLS` (agents) | `.env` | per caller type |
| 4 | **Grant** (machines): tool is in the client's `tools`, or its toolset is in the client's `toolsets` | client registry | machines |
| 5 | **Policy and safety**: machine never destructive, repository allowlist, protected branches, idempotency key, two-step approval | code and registry | everyone |
| 6 | **GitHub**: the App permission and installation allow the endpoint | GitHub | everyone |

Lines 1 to 5 are the connector. Line 6 is GitHub. For machines the token is also narrowed to the client's toolsets and tools.
For people, line 3 is **software-enforced**: the user token carries the App's permissions, so the doctor labels it as such.

## 4. Selector language (one concept for every list)

Every list setting holds **selectors**:

| Selector | Meaning | Example |
|---|---|---|
| `@read`, `@write`, `@destructive`, `@all` | Every tool of that risk tier (`@all` = all) | `@read` |
| a toolset name | Every tool in that toolset | `issues_write` |
| a tool name | One tool | `add_issue_comment` |

Resolution produces a set of tool names. Rules: an **unknown selector is a start-up error** (a typo must never silently enable or
disable a tool); `DISABLED_TOOLS` beats `ENABLED_TOOLS`; selectors are case-sensitive; duplicates are harmless.

## 5. New settings

| Setting | Default | Meaning |
|---|---|---|
| `ENABLED_TOOLS` | unset = no restriction | Server-wide allowlist applied on top of toolset flags |
| `DISABLED_TOOLS` | `[]` | Server-wide denylist (always wins) |
| `HUMAN_TOOLS` | `["@all"]` | Ceiling for signed-in people |
| `MACHINE_TOOLS` | `["@read", "@write"]` | Ceiling for machine clients (destructive is never allowed for machines, whatever is written here) |

Defaults **preserve today's behaviour**; production profiles tighten them. Existing deployments and tests are unaffected.

### Example profiles
| Goal | Settings | GitHub App |
|---|---|---|
| Read-only everywhere | write flags off; `HUMAN_TOOLS=["@read"]`; `MACHINE_TOOLS=["@read"]` | read-only |
| Only issue comments and issues | `ENABLE_ISSUES_WRITE=true`; `ENABLED_TOOLS=["@read","add_issue_comment","issue_write"]`; `HUMAN_TOOLS=["@read","add_issue_comment"]`; `MACHINE_TOOLS=["@read","add_issue_comment","issue_write"]` | Issues: write, everything else read |
| Agents write, people read-only | `ENABLE_ISSUES_WRITE=true`; `HUMAN_TOOLS=["@read"]`; `MACHINE_TOOLS=["@read","issues_write"]` | Issues: write |

## 6. Machine clients: per-tool grants

`MachineClient` gains `tools: list[str]` (default empty, so stored clients keep working). CLI:

```
machine-client create ... [--toolset T ...] [--tool NAME ...]
machine-client update <id> [--add-tool NAME] [--remove-tool NAME] [--tool NAME ...]   # alongside the toolset options
```
Validation at grant time (and again at runtime): the tool exists; it supports machines; it is not destructive; it is inside
`MACHINE_TOOLS`. A grant for a tool whose toolset flag is off has no effect and is reported by the doctor.

**Token permissions.** The installation token requests the permissions of the client's toolsets **plus the toolsets that own its
granted tools**. GitHub permissions are categories, so granting `add_issue_comment` mints a token with `issues: write`. The
connector, not GitHub, limits the client to that one tool. The doctor prints this explicitly.

The principal carries `tools`; machine JWT claims and the service-key verifier are filled from the registry on every request, as
today, so changes apply immediately.

## 7. Design of the code

### 7.1 Tool catalog (single source of truth)
`src/tools/catalog.py` builds `dict[str, ToolInfo]` by **dry registration**: it runs every toolset's `register()` against a recording
stub (no server, no network, no secrets) and captures `name`, `toolset`, `risk`, `callers`, `verified`. Used by selector validation,
the doctor, the probe scripts and the lock-in tests, replacing the regex over source files.

### 7.2 Selectors
`src/config/selectors.py`: `parse(selectors, catalog) -> frozenset[str]` and `validate_settings(settings, catalog)`, called at start-up
in `create_server`. Errors are secret-free `ConfigError`s that list valid names.

### 7.3 Registration
`ScopedMCP.tool` registers a tool only if it passes check 1. If an allowlisted tool's toolset flag is off, start-up logs a warning
(the doctor reports it too).

### 7.4 Policy and visibility
`PolicyEngine.decide(principal, toolset, risk, repo, tool)` gains `tool`. Identity ceilings come from a small `ToolProfile` object
built once at start-up (frozensets, O(1) lookup). Visibility (`runtime.visible`) and call-time enforcement (`runtime.run`) use the same
decision, so a hidden tool is also uncallable. New audit outcome: `denied:tool_not_allowed`.

### 7.5 Start-up record
One log line `tool_profile` with counts per caller type and a hash of the effective profile, so an audit can tell which profile was
live when a call happened.

## 8. The `doctor` command

`python -m cli.doctor [--json] [--strict] [--baseline PATH]`. Read-only; never prints a secret, token or key.

### 8.1 What it does
1. **Validates configuration**: selectors, flags, lists (same code as start-up).
2. **Reads the live facts from GitHub** (same calls as `cli.appinfo`): App permissions, and every installation with its accepted
   permissions, repository selection and suspension state.
3. **Computes the effective capability table** with a pure function (`effective_capabilities`) so it is testable without a network:
   for each tool, is it registered, usable by people, usable by a default read-only machine client, and does GitHub allow it?
   The requirement per tool comes from the recorded matrix (`docs/matrix/*.json`, GitHub's own `x-accepted-github-permissions`).
4. **Checks machine clients**: grants, repositories, expiry, rotation due, clients with write grants.
5. **Compares with an approved baseline** (`docs/approved_permissions.json`, reviewed in the repo): permissions allowed on the App,
   approved write tools, maximum installations.

### 8.2 Verdicts per tool
| Verdict | Meaning |
|---|---|
| `OK` | Registered, allowed by the connector, and GitHub allows it |
| `BLOCKED_BY_GITHUB` | Flag on but the App (or installation) lacks the permission; calls will return 403 |
| `PENDING_ACCEPTANCE` | The App requests a permission the installation has not accepted yet |
| `OFF` | Not registered (flag, allowlist, denylist or unverified) |
| `HIDDEN` | Registered, not offered to that caller type (unsupported or outside the ceiling) |

### 8.3 Findings and severity
| Severity | Examples |
|---|---|
| **ERROR** | A tool is allowed by the connector but blocked by GitHub; an unknown selector; the App has a permission outside the baseline (for example Administration); a machine client holds a tool it may not have |
| **WARN** | Humans can use write tools (software-enforced only); an App permission that no enabled tool uses (over-grant); installation permissions differ from the App (pending acceptance); `ENABLE_UNVERIFIED_TOOLS` or `LOG_GITHUB_CALLS` on in production; `PROTECTED_BRANCHES` empty; a client expires in 14 days or is past its rotation date; a grant with no effect because the toolset is off |
| **INFO** | Counts of tools per caller type; machine clients with write grants; the effective profile hash |

### 8.4 Output and exit codes
Human-readable sections, or `--json` for pipelines. Exit `0` clean, `1` warnings only, `2` errors. With `--strict`, warnings also fail.
Intended uses: a **deploy gate** in CI, a **scheduled drift check** against the production App, and a manual check before and after a
permission change.

### 8.5 Illustrative output (example, not real data)
```
Profile            humans: 28 read + 2 write | machines (default client): 25 read
GitHub App         acme-prod-ro  permissions: contents=read issues=write metadata=read pull_requests=read actions=read
Installation 123   accepted: issues=write ... (matches App)

TOOL                     REGISTERED  HUMANS  MACHINES  GITHUB
add_issue_comment        yes         yes     grant     OK        (issues=write)
issue_write              yes         no      grant     OK
create_or_update_file    off         -       -         OFF       (contents=write not granted)

WARN  humans can use write tools: add_issue_comment (software-enforced; GitHub allows issues=write)
ERROR none
exit 1
```

## 9. Implementation plan

Order is by dependency. Each step ends with its tests passing and the lock-in tests still green.

| Step | Work | Files | Acceptance | Size |
|---|---|---|---|---|
| 1 | Tool catalog by dry registration; switch probe scripts and lock-in tests to it | `src/tools/catalog.py`, `scripts/*`, tests | Catalog equals the registered tool set (46); names unique; tests use it | S |
| 2 | Selector language and settings, start-up validation | `src/config/selectors.py`, `settings.py` | Aliases, toolsets and names resolve; unknown selector fails start-up; precedence tested | S |
| 3 | Registration filter (`ENABLED_TOOLS`, `DISABLED_TOOLS`) | `src/tools/base.py`, `registry.py` | Only selected tools are registered; denylist wins; warning when a toolset is off | S |
| 4 | Identity ceilings (`HUMAN_TOOLS`, `MACHINE_TOOLS`) in policy, visibility and runtime; `tool_profile` log; new audit outcome | `src/policy`, `src/tools/base.py`, `main.py` | A human read-only profile hides and refuses writes; machine cap enforced; defaults unchanged | M |
| 5 | Machine per-tool grants: model, registry validation, CLI, token permissions, claims, `whoami` | `src/auth`, `src/cli/admin.py` | Granting one tool works and mints the category permission; old stored clients load; destructive refused | M |
| 6 | Capability engine and the doctor, baseline file, JSON and exit codes | `src/policy/capabilities.py`, `src/cli/doctor.py` | Pure function fully tested; golden output; no secret in any output; drift cases detected | M |
| 7 | Docs: runbook permission-change checklist and profiles, README, `.env.example`, matrix and lock-in updates; CI uses `doctor --strict` | `docs/`, CI config | A new engineer can change a profile from the runbook alone | S |
| 8 | Live verification on the sandbox: human read-only plus one write tool; an agent granted one tool; doctor against the real App | sandbox | Audit log shows allowed, refused and `denied:tool_not_allowed` as expected; doctor flags a deliberately wrong flag | S |

## 10. Test strategy

- **Unit**: selector parsing and errors; catalog; capability function over a table of (flags, lists, App permissions) cases.
- **Integration**: in-memory server with each profile; visibility lists per caller type; call-time refusal; machine grants and token
  permissions; backward compatibility with stored clients.
- **Security**: a hidden tool is uncallable; a destructive tool cannot be granted to a machine by any route; no secret appears in doctor output.
- **Property-style**: for every tool and caller type, `visible` and `allowed at call time` agree.
- **Lock-in**: existing matrix tests keep passing; add a test that the baseline file and `TOOLSET_PERMISSIONS` do not contradict each other.
- **Live**: step 8 above, with results recorded in the matrix notes.

## 11. Risks and edge cases

| Risk | Mitigation |
|---|---|
| A typo silently enables or disables a tool | Unknown selector is a start-up error |
| Granting one tool exposes its whole category at GitHub | Documented; doctor prints the effective token permission |
| People's tool ceiling is not GitHub-enforced | Doctor labels it software-enforced; recommend Option B/C for production |
| Config and grants disagree (grant for an off toolset) | Doctor warning; grant has no effect |
| Drift on GitHub (someone adds a permission) | Doctor baseline check in CI and on a schedule |
| Catalog built by dry registration breaks when a tool module changes | The catalog is exercised by the lock-in tests on every run |
| Restart needed to change profiles | Accepted; runtime disabling is the P4 kill switch |

## 12. Decisions requested

1. Approve the selector language and the four settings (`ENABLED_TOOLS`, `DISABLED_TOOLS`, `HUMAN_TOOLS`, `MACHINE_TOOLS`) and their defaults.
2. The list of write tools actually needed, so the first production profile and the baseline file can be written.
3. Whether the doctor should fail deploys on warnings (`--strict`) or only on errors.
