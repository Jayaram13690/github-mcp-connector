"""Admin CLI: manage machine clients and service keys.

    github-mcp-admin machine-client create --owner platform-team --tenant default \
        --installation-id 123456 --repo myorg/api --repo myorg/web [--toolset issues_write]
    github-mcp-admin machine-client list | rotate <id> | revoke <id>
    github-mcp-admin service-key create --client-id <id> [--days 90] | revoke <key_id>

Secrets are printed once, at creation or rotation, and never stored in clear text.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from collections.abc import Sequence

from auth.machine_clients import MAX_LIFETIME_DAYS, StoreMachineRegistry
from auth.storage import build_machine_store
from config import ConfigError, Risk, Toolset, load_settings
from config.toolsets import TOOLSET_RISK


def _toolset(value: str) -> Toolset:
    try:
        toolset = Toolset(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"unknown toolset {value!r}; choose from {[t.value for t in Toolset]}") from None
    if TOOLSET_RISK[toolset] is Risk.DESTRUCTIVE:
        raise argparse.ArgumentTypeError("destructive toolsets cannot be granted to machine clients (no human approval)")
    return toolset


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="github-mcp-admin", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    groups = parser.add_subparsers(dest="group", required=True)

    mc = groups.add_parser("machine-client").add_subparsers(dest="action", required=True)
    create = mc.add_parser("create")
    create.add_argument("--owner", required=True, help="person or team accountable for this client")
    create.add_argument("--tenant", default=None, help="tenant id (default: TENANT_ID setting)")
    create.add_argument("--installation-id", type=int, required=True)
    create.add_argument("--repo", action="append", required=True, help="owner/repo; repeatable")
    create.add_argument("--toolset", action="append", type=_toolset, help="default: read-only toolsets; repeatable")
    create.add_argument("--days", type=int, default=MAX_LIFETIME_DAYS)
    mc.add_parser("list")
    for name in ("rotate", "revoke"):
        mc.add_parser(name).add_argument("client_id")

    update = mc.add_parser("update", help="change a client's repos/toolsets/state in place (applies immediately)")
    update.add_argument("client_id")
    update.add_argument("--repo", action="append", help="REPLACE the whole allowlist; repeatable")
    update.add_argument("--add-repo", action="append", default=[], help="owner/repo to add; repeatable")
    update.add_argument("--remove-repo", action="append", default=[], help="owner/repo to remove; repeatable")
    update.add_argument("--toolset", action="append", type=_toolset, help="REPLACE all toolsets; repeatable")
    update.add_argument("--add-toolset", action="append", type=_toolset, default=[], help="repeatable")
    update.add_argument("--remove-toolset", action="append", type=_toolset, default=[], help="repeatable")
    state = update.add_mutually_exclusive_group()
    state.add_argument("--disable", action="store_true", help="block the client without deleting it")
    state.add_argument("--enable", action="store_true")

    sk = groups.add_parser("service-key").add_subparsers(dest="action", required=True)
    sk_create = sk.add_parser("create")
    sk_create.add_argument("--client-id", required=True)
    sk_create.add_argument("--days", type=int, default=MAX_LIFETIME_DAYS)
    sk.add_parser("revoke").add_argument("key_id")
    return parser


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i.lower() for i in items))


def compute_update(client, args: argparse.Namespace) -> dict:  # noqa: ANN001
    """Turn replace/add/remove flags into the new allowlist, toolsets and state. Raises ValueError on misuse."""
    if args.repo and (args.add_repo or args.remove_repo):
        raise ValueError("use --repo (replace) or --add-repo/--remove-repo, not both")
    if args.toolset and (args.add_toolset or args.remove_toolset):
        raise ValueError("use --toolset (replace) or --add-toolset/--remove-toolset, not both")

    changes: dict = {}
    if args.repo or args.add_repo or args.remove_repo:
        repos = _dedupe(args.repo) if args.repo else _dedupe([*client.repo_allowlist, *args.add_repo])
        removed = {r.lower() for r in args.remove_repo}
        changes["repo_allowlist"] = [r for r in repos if r not in removed]
    if args.toolset or args.add_toolset or args.remove_toolset:
        base = list(args.toolset) if args.toolset else [*client.toolsets, *args.add_toolset]
        changes["toolsets"] = [t for t in dict.fromkeys(base) if t not in set(args.remove_toolset)]
    if args.disable:
        changes["disabled"] = True
    elif args.enable:
        changes["disabled"] = False
    if not changes:
        raise ValueError("nothing to change: pass --repo/--add-repo/--remove-repo, --toolset/--add-toolset/--remove-toolset, --disable or --enable")
    return changes


def _fmt(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.UTC).strftime("%Y-%m-%d")


async def run(args: argparse.Namespace, registry: StoreMachineRegistry, default_tenant: str) -> int:
    if args.group == "machine-client":
        if args.action == "create":
            client, secret = await registry.create_client(
                owner=args.owner,
                tenant_id=args.tenant or default_tenant,
                installation_id=args.installation_id,
                toolsets=args.toolset,
                repo_allowlist=args.repo,
                days=args.days,
            )
            print(f"client_id:  {client.client_id}")
            print(f"secret:     {secret}   (shown once; store it in a vault)")
            print(f"toolsets:   {', '.join(t.value for t in client.toolsets)}")
            print(f"repos:      {', '.join(client.repo_allowlist)}")
            print(f"expires:    {_fmt(client.expires_at)}   rotate by: {_fmt(client.rotate_by)}")
        elif args.action == "list":
            for c in await registry.list_clients():
                state = "disabled" if c.disabled else ("expired" if not c.active() else "active")
                print(f"{c.client_id}  {state:8}  owner={c.owner}  tenant={c.tenant_id}  expires={_fmt(c.expires_at)}  repos={','.join(c.repo_allowlist)}")
        elif args.action == "update":
            current = await registry.get(args.client_id)
            if current is None:
                print("unknown client", file=sys.stderr)
                return 1
            result = await registry.update_client(args.client_id, **compute_update(current, args))
            assert result is not None
            before, after = result
            print(f"updated {after.client_id} (takes effect on its next request; tokens already issued follow the new scope)")
            if before.repo_allowlist != after.repo_allowlist:
                print(f"  repos:    {', '.join(before.repo_allowlist)}  ->  {', '.join(after.repo_allowlist)}")
            if before.toolsets != after.toolsets:
                print(f"  toolsets: {', '.join(t.value for t in before.toolsets)}  ->  {', '.join(t.value for t in after.toolsets)}")
            if before.disabled != after.disabled:
                print(f"  state:    {'disabled' if before.disabled else 'enabled'}  ->  {'disabled' if after.disabled else 'enabled'}")
        elif args.action == "rotate":
            secret = await registry.rotate_secret(args.client_id)
            if secret is None:
                print("unknown client", file=sys.stderr)
                return 1
            print(f"new secret: {secret}   (shown once; the old secret no longer works)")
        elif args.action == "revoke":
            if not await registry.revoke_client(args.client_id):
                print("unknown client", file=sys.stderr)
                return 1
            print("revoked (its service keys stop working immediately)")
    else:
        if args.action == "create":
            try:
                key = await registry.create_service_key(args.client_id, args.days)
            except (LookupError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"service key: {key}   (shown once; send as 'Authorization: Bearer <key>')")
        else:
            if not await registry.revoke_service_key(args.key_id):
                print("unknown key", file=sys.stderr)
                return 1
            print("revoked")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings()
        registry = StoreMachineRegistry(build_machine_store(settings))
    except (ConfigError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        return asyncio.run(run(args, registry, settings.tenant_id))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
