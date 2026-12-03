from __future__ import annotations

from typing import Any

from config import Toolset
from github.validators import Owner, Ref, Repo
from tools.base import READ_ONLY, ToolDeps

TOOLSET = Toolset.GIT


def register(d: ToolDeps) -> None:
    svc, rt = d.services.repos, d.runtime

    @d.mcp.tool(
        name="get_repository_tree",
        description="Get the git tree of a repository at a ref (branch, tag or SHA).",
        annotations=READ_ONLY,
    )
    async def get_repository_tree(owner: Owner, repo: Repo, tree_sha: Ref = "HEAD", recursive: bool = False) -> dict[str, Any]:
        return await rt.run(
            TOOLSET, "get_repository_tree", lambda t: svc.get_repository_tree(t, owner, repo, tree_sha, recursive),
            repo=f"{owner}/{repo}",
            arguments={"owner": owner, "repo": repo, "tree_sha": tree_sha, "recursive": recursive},
        )
