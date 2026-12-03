"""Build docs/TOOLSET_MATRIX.md from the two recorded result sets (Phase 4, Step 4). Developer tool.

    $env:PYTHONPATH = "src"
    uv run python scripts/build_matrix.py

Inputs:  docs/matrix/machine_results.json (probe_tools.py) and docs/matrix/user_results.json (build_user_results.py).
Output:  docs/TOOLSET_MATRIX.md. Nothing in the table is typed by hand except the NOTES below, which explain results.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

MACHINE = Path("docs/matrix/machine_results.json")
USER = Path("docs/matrix/user_results.json")
OUT = Path("docs/TOOLSET_MATRIX.md")
LEVEL = {"read": 1, "write": 2}
DECISION_D2 = {"create_repository", "fork_repository"}

# Human explanations attached to specific tools. Keep short; the evidence is in the JSON files.
NOTES = {
    "get_me": "User-only: installation tokens cannot call /user (403).",
    "get_teams": "GitHub requires organisation permission members=read, which the App does not have. Also no org on a personal account.",
    "get_team_members": "Needs an organisation team; not exercised. Same members=read requirement as get_teams.",
    "get_latest_release": "404 for both callers because the sandbox has no releases; the endpoint itself is reachable (contents=read).",
    "search_code": "Works (26 results for a Flask query under an installation token). Returned 0 for our repositories for both callers; cause unverified (likely indexing).",
    "update_pull_request_branch": "Machine: 422 'no new commits on the base branch'. User: 202 after main received a new commit.",
    "cancel_workflow_run": "User: 409 because the run had already completed (race). Machine: 202.",
    "add_reply_to_pull_request_comment": "Works given a comment id (find it with list_pull_request_review_comments). Not run as machine.",
    "list_pull_request_review_comments": "Added in Phase 4 step 5 so an agent can find a comment id. Machine: ok. User path not yet run.",
    "merge_pull_request": "GitHub needs contents=write for the merge call. Destructive: approval flow verified; machines never see it.",
    "delete_file": "Approval flow verified, including a refused tampered call. Machines never see it.",
    "create_repository": "Not exercised (decision D2). Not registered unless ENABLE_UNVERIFIED_TOOLS is on.",
    "fork_repository": "Not exercised (decision D2): not tested live. GitHub's docs say fork works with GitHub Apps installed on both the source and destination accounts. Not registered unless ENABLE_UNVERIFIED_TOOLS is on.",
    "get_job_logs": "302 redirect to the log blob, fetched without credentials. Works for both callers.",
    "create_or_update_file": "Editing .github/workflows/* additionally needs workflows=write (not granted).",
    "create_branch": "Decisive request is the ref creation (contents=write); earlier lookups need only read.",
    "whoami": "Local: no GitHub call.",
}

_ORDER = ["ok", "approval_requested", "precondition", "not_found", "denied", "policy_denied", "rate_limited", "error", "hidden", "skipped"]


def alternatives(header: str | None) -> list[dict[str, str]]:
    """'issues=write; pull_requests=write' means either; 'contents=write,workflows=write' means both together."""
    out = []
    for alt in (header or "").split(";"):
        alt = alt.strip()
        if "=" not in alt or alt.startswith("allows_"):
            continue
        out.append({k.strip(): v.strip() for k, v in (p.split("=") for p in alt.split(","))})
    return out


def satisfied(header: str | None, ours: dict[str, str]) -> bool | None:
    """True/False whether `ours` covers the endpoint's requirement; None when GitHub sent no requirement."""
    alts = alternatives(header)
    if not alts:
        return None
    return any(all(LEVEL.get(ours.get(p, ""), 0) >= LEVEL[lvl] for p, lvl in alt.items()) for alt in alts)


def parse_perms(text: str) -> dict[str, str]:
    return {k: v for k, v in (p.split("=") for p in text.split(", ") if "=" in p)}


def label(results: list[dict[str, Any]] | None, tool: str) -> str:
    """One word for what happened on a caller path."""
    if not results:
        return "not run" if tool not in DECISION_D2 else "skipped (D2)"
    outcomes = {r["outcome"] for r in results}
    if "hidden" in outcomes:
        return "hidden (by policy)"
    if outcomes == {"skipped"}:
        return "skipped"
    if "ok" in outcomes:
        extra = outcomes - {"ok"}
        if extra & {"approval_requested"}:
            return "ok (approval flow)"
        return "ok" if not extra else "ok (some calls: " + ", ".join(sorted(extra)) + ")"
    for o in _ORDER:
        if o in outcomes:
            return o.replace("_", " ")
    return "unknown"


def load(path: Path) -> dict[str, list[dict[str, Any]]]:
    by_tool: dict[str, list[dict[str, Any]]] = {}
    for r in json.loads(path.read_text(encoding="utf-8"))["results"]:
        by_tool.setdefault(r["tool"], []).append(r)
    return by_tool


def build_rows(machine: dict, user: dict) -> list[dict[str, Any]]:
    rows = []
    for tool in sorted(set(machine) | set(user)):
        m, u = machine.get(tool), user.get(tool)
        sample = (m or u)[0]
        header = next((r["required_permission"] for src in (m, u) for r in reversed(src or []) if r.get("required_permission")), None)
        ours = parse_perms(sample["our_permissions"])
        fit = satisfied(header, ours)
        rows.append({
            "tool": tool, "toolset": sample["toolset"], "risk": sample["risk"],
            "user": label(u, tool), "machine": label(m, tool),
            "requires": header or "-", "we_request": sample["our_permissions"],
            "fit": "-" if fit is None else ("yes" if fit else "NO"),
            "note": NOTES.get(tool, ""),
        })
    return rows


def render(rows: list[dict[str, Any]], machine_meta: dict, user_meta: dict) -> str:
    both = sum(1 for r in rows if r["user"].startswith("ok") and r["machine"].startswith("ok"))
    gaps = [r["tool"] for r in rows if r["fit"] == "NO"]
    lines = [
        "# Toolset compatibility matrix",
        "",
        "Generated by `scripts/build_matrix.py` from `docs/matrix/machine_results.json` and `docs/matrix/user_results.json`.",
        f"Machine run: {machine_meta.get('generated_at', '?')} (installation {machine_meta.get('installation_id', '?')}). "
        f"User run: {user_meta.get('generated_at', '?')} (from the server's audit and GitHub call logs).",
        "",
        f"**{len(rows)} tools. {both} work for both signed-in users and machine clients.** "
        f"Permission gaps (GitHub needs more than we request): **{', '.join(gaps) if gaps else 'none'}**.",
        "",
        "Outcome words: **ok** worked; **precondition** the endpoint was reached and permitted but current state refused it (405/409/422); "
        "**not found** 404; **hidden (by policy)** the caller never sees the tool; **skipped / not run** not exercised.",
        "",
        "| Tool | Toolset | Risk | User | Machine | GitHub requires | We request | Fit | Note |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| `{r['tool']}` | {r['toolset']} | {r['risk']} | {r['user']} | {r['machine']} | {r['requires']} | {r['we_request']} | {r['fit']} | {r['note']} |"
        )
    lines += [
        "",
        "Fit compares the endpoint's required permission with what the **toolset mapping** requests for an installation token "
        "(`src/auth/permissions.py`). Alternatives separated by `;` mean either is enough; items joined by `,` are needed together.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    for path in (MACHINE, USER):
        if not path.is_file():
            print(f"error: {path} not found", file=sys.stderr)
            return 2
    rows = build_rows(load(MACHINE), load(USER))
    meta = lambda p: json.loads(p.read_text(encoding="utf-8"))["meta"]  # noqa: E731
    OUT.write_text(render(rows, meta(MACHINE), meta(USER)), encoding="utf-8")
    print(f"wrote {OUT}: {len(rows)} tools")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
