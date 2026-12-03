import argparse

import pytest
from key_value.aio.stores.memory import MemoryStore

from auth import MachineJWTVerifier, MachineTokenIssuer
from auth.machine_clients import StoreMachineRegistry
from auth.token_source import principal_from_access_token
from cli.admin import build_parser, compute_update, run
from config import READ_TOOLSETS, Toolset

SIGNING = "s" * 40


@pytest.fixture
def registry():
    return StoreMachineRegistry(MemoryStore())


async def make(registry, repos=("Org/Api",)):
    return await registry.create_client(
        owner="team", tenant_id="t1", installation_id=7, toolsets=None, repo_allowlist=list(repos)
    )


async def cli(registry, *argv):
    return await run(build_parser().parse_args(["machine-client", "update", *argv]), registry, "default")


# --------------------------------------------------------------- registry
async def test_update_changes_scope_and_keeps_secret_expiry_and_service_keys(registry):
    client, secret = await make(registry)
    key = await registry.create_service_key(client.client_id)
    before, after = await registry.update_client(
        client.client_id, repo_allowlist=["org/api", "org/web"], toolsets=[Toolset.ISSUES, Toolset.ISSUES_WRITE]
    )
    assert after.repo_allowlist == ["org/api", "org/web"] and after.toolsets == [Toolset.ISSUES, Toolset.ISSUES_WRITE]
    assert (after.secret_hash, after.expires_at, after.rotate_by) == (before.secret_hash, before.expires_at, before.rotate_by)
    assert await registry.authenticate(client.client_id, secret)  # same secret still works
    assert await registry.authenticate_service_key(key)  # same service key still works


async def test_update_is_revalidated_like_creation(registry):
    client, _ = await make(registry)
    for bad in ([], ["noslash"], ["org/api", "other/x"]):
        with pytest.raises(ValueError):
            await registry.update_client(client.client_id, repo_allowlist=bad)
    assert (await registry.get(client.client_id)).repo_allowlist == ["org/api"]  # failed updates change nothing


async def test_update_unknown_client_returns_none(registry):
    assert await registry.update_client("mc_nope", disabled=True) is None


async def test_disable_blocks_everything_and_enable_restores(registry):
    client, secret = await make(registry)
    key = await registry.create_service_key(client.client_id)
    issuer = MachineTokenIssuer(SIGNING, "http://x", "http://x/mcp", 900)
    token = issuer.issue(client)
    verifier = MachineJWTVerifier(issuer, registry)

    await registry.update_client(client.client_id, disabled=True)
    assert await registry.authenticate(client.client_id, secret) is None
    assert await registry.authenticate_service_key(key) is None
    assert await verifier.verify_token(token) is None

    await registry.update_client(client.client_id, disabled=False)
    assert await registry.authenticate(client.client_id, secret)
    assert await verifier.verify_token(token)  # same token valid again


async def test_already_issued_token_follows_the_new_scope_immediately(registry):
    client, _ = await make(registry)
    issuer = MachineTokenIssuer(SIGNING, "http://x", "http://x/mcp", 900)
    token = issuer.issue(client)  # issued while the client only had the original scope
    verifier = MachineJWTVerifier(issuer, registry)

    await registry.update_client(client.client_id, repo_allowlist=["org/api", "org/web"], toolsets=[Toolset.ISSUES])
    principal = principal_from_access_token(await verifier.verify_token(token), "x")
    assert principal.repo_allowlist == frozenset({"org/api", "org/web"})
    assert principal.toolsets == frozenset({Toolset.ISSUES})

    await registry.update_client(client.client_id, repo_allowlist=["org/api"])  # narrowing also applies at once
    principal = principal_from_access_token(await verifier.verify_token(token), "x")
    assert principal.repo_allowlist == frozenset({"org/api"})


# -------------------------------------------------------------------- CLI
async def test_cli_add_and_remove_repos(registry, capsys):
    client, _ = await make(registry)
    assert await cli(registry, client.client_id, "--add-repo", "Org/Web", "--add-repo", "org/docs") == 0
    assert (await registry.get(client.client_id)).repo_allowlist == ["org/api", "org/web", "org/docs"]
    assert "repos:" in capsys.readouterr().out
    assert await cli(registry, client.client_id, "--remove-repo", "ORG/WEB") == 0  # case-insensitive
    assert (await registry.get(client.client_id)).repo_allowlist == ["org/api", "org/docs"]


async def test_cli_replace_repos_and_dedupe(registry):
    client, _ = await make(registry)
    assert await cli(registry, client.client_id, "--repo", "org/a", "--repo", "ORG/a", "--repo", "org/b") == 0
    assert (await registry.get(client.client_id)).repo_allowlist == ["org/a", "org/b"]


async def test_cli_cannot_remove_the_last_repo(registry):
    client, _ = await make(registry)
    with pytest.raises(ValueError):
        await cli(registry, client.client_id, "--remove-repo", "org/api")
    assert (await registry.get(client.client_id)).repo_allowlist == ["org/api"]


async def test_cli_toolset_add_remove_replace(registry):
    client, _ = await make(registry)
    assert set(client.toolsets) == READ_TOOLSETS
    await cli(registry, client.client_id, "--add-toolset", "issues_write")
    assert Toolset.ISSUES_WRITE in (await registry.get(client.client_id)).toolsets
    await cli(registry, client.client_id, "--remove-toolset", "issues_write", "--remove-toolset", "actions")
    got = set((await registry.get(client.client_id)).toolsets)
    assert Toolset.ISSUES_WRITE not in got and Toolset.ACTIONS not in got
    await cli(registry, client.client_id, "--toolset", "issues", "--toolset", "repos")
    assert set((await registry.get(client.client_id)).toolsets) == {Toolset.ISSUES, Toolset.REPOS}


def test_cli_rejects_destructive_toolsets_on_update():
    for flag in ("--toolset", "--add-toolset"):
        with pytest.raises(SystemExit):
            build_parser().parse_args(["machine-client", "update", "mc_x", flag, "pull_requests_destructive"])


async def test_cli_disable_enable_and_unknown_client(registry, capsys):
    client, secret = await make(registry)
    assert await cli(registry, client.client_id, "--disable") == 0
    assert "enabled  ->  disabled" in capsys.readouterr().out
    assert await registry.authenticate(client.client_id, secret) is None
    assert await cli(registry, client.client_id, "--enable") == 0
    assert await registry.authenticate(client.client_id, secret)
    assert await cli(registry, "mc_unknown", "--disable") == 1


async def test_cli_misuse_is_rejected(registry):
    client, _ = await make(registry)
    with pytest.raises(ValueError, match="nothing to change"):
        await cli(registry, client.client_id)
    with pytest.raises(ValueError, match="not both"):
        await cli(registry, client.client_id, "--repo", "org/a", "--add-repo", "org/b")
    with pytest.raises(ValueError, match="not both"):
        await cli(registry, client.client_id, "--toolset", "issues", "--add-toolset", "repos")
    with pytest.raises(SystemExit):  # --disable and --enable are mutually exclusive
        build_parser().parse_args(["machine-client", "update", "x", "--disable", "--enable"])


def test_compute_update_is_pure():
    ns = argparse.Namespace(repo=None, add_repo=["o/x"], remove_repo=[], toolset=None, add_toolset=[], remove_toolset=[], disable=False, enable=False)

    class C:
        repo_allowlist = ["o/a"]
        toolsets = [Toolset.ISSUES]

    assert compute_update(C(), ns) == {"repo_allowlist": ["o/a", "o/x"]}


async def test_validation_errors_are_one_readable_line_not_a_pydantic_report(registry):
    client, _ = await make(registry)
    for call in (
        lambda: registry.update_client(client.client_id, repo_allowlist=[]),
        lambda: registry.update_client(client.client_id, repo_allowlist=["a/b", "c/d"]),
        lambda: registry.create_client(owner="t", tenant_id="t", installation_id=1, toolsets=None, repo_allowlist=["bad"]),
    ):
        with pytest.raises(ValueError) as e:
            await call()
        message = str(e.value)
        assert "\n" not in message and "pydantic" not in message and "errors.pydantic.dev" not in message
        assert "repo_allowlist" in message
