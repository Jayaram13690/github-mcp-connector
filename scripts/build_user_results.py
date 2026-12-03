"""Build docs/matrix/user_results.json from a server log (Phase 4, Step 3). Developer tool, not production code.

    $env:PYTHONPATH = "src"
    uv run python scripts/build_user_results.py --log server.log

Reads the connector's JSON log lines and, for every tool call made by a SIGNED-IN USER, pairs the audit record
(actor, tool, risk, outcome) with the GitHub calls that carry the same request ID (method, path, status and GitHub's
required-permission header, logged when LOG_GITHUB_CALLS=true). Results come from the server's own record, not from what a
model says it did. Machine actors are ignored here (see probe_tools.py for those).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

AUDIT = "github_mcp.audit"
CALLS = "github_mcp.github_calls"
OUT = Path("docs/matrix/user_results.json")


def outcome_from_audit(outcome: str) -> str:
    """Map the audit outcome vocabulary onto the probe vocabulary used in the matrix."""
    if outcome in ("ok", "replay"):
        return "ok"
    if outcome == "approval_requested":
        return "approval_requested"  # the first step of a destructive tool: preview issued, nothing changed
    if outcome.startswith("denied"):
        return "policy_denied"
    if outcome.startswith("error:"):
        status = outcome.split(":", 1)[1]
        return {"403": "denied", "404": "not_found", "405": "precondition", "409": "precondition", "422": "precondition", "429": "rate_limited"}.get(status, "error")
    return "error"


def read_log(path: Path) -> list[dict[str, Any]]:
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("logger") in (AUDIT, CALLS):
            records.append(rec)
    return records


def build(records: list[dict[str, Any]], actor_prefix: str = "user:") -> dict[str, Any]:
    from auth.permissions import TOOLSET_PERMISSIONS
    from config import Toolset
    try:
        from scripts.probe_tools import fmt_permissions, required_permission
    except ModuleNotFoundError:  # launched as `python scripts/build_user_results.py`: siblings are top-level modules
        from probe_tools import fmt_permissions, required_permission

    calls_by_request: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        if r["logger"] == CALLS:
            calls_by_request[r["request_id"]].append(
                {"method": r.get("method"), "path": r.get("path"), "status": r.get("status"), "accepted_permissions": r.get("accepted_permissions")}
            )

    results = []
    for r in records:
        if r["logger"] != AUDIT or not str(r.get("actor", "")).startswith(actor_prefix):
            continue
        requests = calls_by_request.get(r["request_id"], [])
        toolset = Toolset(r["toolset"])
        real = [q for q in requests if not q["path"].startswith("/app/installations")]
        outcome = outcome_from_audit(r["outcome"])
        # A call the connector refused itself (policy) or only previewed (approval) did not do the tool's real work: any
        # GitHub request it made was a lookup (for example the default branch), so it must not define the requirement.
        did_real_work = outcome not in ("policy_denied", "approval_requested")
        results.append({
            "tool": r["tool"],
            "toolset": r["toolset"],
            "risk": r["risk"],
            "outcome": outcome,
            "audit_outcome": r["outcome"],
            "http_status": real[-1]["status"] if real and did_real_work else None,
            "required_permission": required_permission(requests) if did_real_work else None,
            "our_permissions": fmt_permissions(TOOLSET_PERMISSIONS[toolset]),
            "detail": "",
            "requests": requests,
            "ts": r.get("ts"),
        })
    return {
        "meta": {"kind": "user", "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tool_calls": len(results),
                 "note": "Built from the server log: audit lines paired with GitHub call lines by request id."},
        "results": results,
    }


def summarize(payload: dict[str, Any]) -> None:
    from collections import Counter

    results = payload["results"]
    print(f"{len(results)} user tool calls; outcomes: {dict(Counter(r['outcome'] for r in results))}")
    seen: set[str] = set()
    for r in results:
        mark = "" if r["tool"] not in seen else "  (again)"
        seen.add(r["tool"])
        print(f"  {r['outcome']:<18} {r['tool']:<34} {r['http_status'] or '-':<4} {r['required_permission'] or ''}{mark}")
    without_calls = [r["tool"] for r in results if not r["requests"] and r["outcome"] not in ("policy_denied", "approval_requested")]
    if without_calls:
        print("no GitHub call recorded for:", sorted(set(without_calls)), "(was LOG_GITHUB_CALLS=true?)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--log", required=True, help="path to the connector's log file (JSON lines)")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args()
    path = Path(args.log)
    if not path.is_file():
        print(f"error: {path} not found", file=sys.stderr)
        return 2
    payload = build(read_log(path))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summarize(payload)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
