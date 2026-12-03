import pytest
from fastmcp.exceptions import ToolError

from scripts.seed_sandbox import BRANCH, ISSUE_TITLE, LABEL, NOTES, WORKFLOW, MissingWorkflow, seed

READ_TOOLS = {"get_file_contents", "list_branches", "list_pull_requests", "list_issues", "get_issue_comments", "list_workflow_runs"}


class FakeRepo:
    """Tool-level fake of the sandbox repo. Records every write so tests can assert on them."""

    def __init__(self, workflow=True):
        self.files = {("main", WORKFLOW): "sha-wf", ("main", "README.md"): "sha-readme"} if workflow else {("main", "README.md"): "sha-readme"}
        self.branches = {"main"}
        self.prs: list[dict] = []
        self.issues: list[dict] = []
        self.comments: dict[int, list[str]] = {}
        self.labels: set[str] = set()
        self.writes: list[tuple[str, dict]] = []

    async def __call__(self, tool, args):
        if tool not in READ_TOOLS:
            self.writes.append((tool, args))
        handler = getattr(self, f"_{tool}")
        return handler(args)

    # reads
    def _get_file_contents(self, a):
        key = (a.get("ref") or "main", a["path"])
        if key not in self.files:
            raise ToolError("Not found, or the app has no access to it.")
        return {"type": "file", "path": a["path"], "sha": self.files[key]}

    def _list_branches(self, a):
        return {"items": [{"name": b} for b in sorted(self.branches)]}

    def _list_pull_requests(self, a):
        return {"items": [p for p in self.prs if p["state"] == a["state"]]}

    def _list_issues(self, a):
        return {"items": self.issues}

    def _get_issue_comments(self, a):
        return {"items": [{"body": b} for b in self.comments.get(a["number"], [])]}

    def _list_workflow_runs(self, a):
        return {"items": [{"id": 1}]}

    # writes
    def _create_branch(self, a):
        assert a["branch"] != "main", "must never create/modify the default branch"
        self.branches.add(a["branch"])
        return {"branch": a["branch"]}

    def _create_or_update_file(self, a):
        assert a["branch"] != "main", "seed must never commit to the default branch"
        key = (a["branch"], a["path"])
        if key in self.files:
            assert a.get("sha") == self.files[key], "updating an existing file requires its current sha"
        self.files[key] = f"sha-{len(self.writes)}"
        return {}

    def _create_pull_request(self, a):
        assert a["head"] != a["base"]
        pr = {"number": 3 + len(self.prs), "head": a["head"], "state": "open", "title": a["title"]}
        self.prs.append(pr)
        return pr

    def _label_write(self, a):
        if a["name"] in self.labels:
            raise ToolError("GitHub could not process the request. GitHub says: already_exists")
        self.labels.add(a["name"])
        return {}

    def _issue_write(self, a):
        issue = {"number": 10 + len(self.issues), "title": a["title"], "labels": a.get("labels")}
        self.issues.append(issue)
        return issue

    def _add_issue_comment(self, a):
        self.comments.setdefault(a["number"], []).append(a["body"])
        return {}


async def test_seeds_everything_once_and_never_touches_the_default_branch():
    repo = FakeRepo()
    report = await seed(repo, "o", "mcp-sandbox")

    assert BRANCH in repo.branches
    assert ("probe/feature", NOTES) in repo.files
    assert [p["head"] for p in repo.prs] == [BRANCH]
    assert LABEL in repo.labels
    assert [i["title"] for i in repo.issues] == [ISSUE_TITLE] and repo.issues[0]["labels"] == [LABEL]
    assert len(repo.comments[repo.issues[0]["number"]]) == 2
    assert report.facts["workflow_runs"] == 1 and report.facts["pull_request"] and report.facts["issue"]
    assert all(args.get("branch") != "main" for _, args in repo.writes)


async def test_second_run_changes_nothing():
    repo = FakeRepo()
    await seed(repo, "o", "mcp-sandbox")
    first_writes = len(repo.writes)

    again = await seed(repo, "o", "mcp-sandbox")

    new_writes = repo.writes[first_writes:]
    assert [t for t, _ in new_writes if t != "label_write"] == []  # only the label probe (422 -> found) is attempted
    assert again.actions == [] or again.actions == [f"create label {LABEL}"]
    assert len(repo.prs) == 1 and len(repo.issues) == 1 and len(repo.comments[repo.issues[0]["number"]]) == 2


async def test_partial_state_is_completed_not_duplicated():
    repo = FakeRepo()
    repo.branches.add(BRANCH)
    repo.issues.append({"number": 5, "title": ISSUE_TITLE, "labels": [LABEL]})
    repo.comments[5] = ["Probe comment 1"]
    await seed(repo, "o", "mcp-sandbox")
    assert len(repo.issues) == 1 and len(repo.comments[5]) == 2  # only the missing comment was added
    assert len([w for w in repo.writes if w[0] == "create_branch"]) == 0


async def test_dry_run_makes_no_writes_and_lists_the_plan():
    repo = FakeRepo()
    report = await seed(repo, "o", "mcp-sandbox", dry_run=True)
    assert repo.writes == []
    assert any("create branch" in a for a in report.actions) and any("pull request" in a for a in report.actions)


async def test_workflow_with_yaml_extension_is_accepted():
    repo = FakeRepo(workflow=False)
    repo.files[("main", ".github/workflows/sandbox-ci.yaml")] = "sha-wf"
    report = await seed(repo, "o", "mcp-sandbox")
    assert "workflow .github/workflows/sandbox-ci.yaml" in report.found


async def test_missing_workflow_stops_before_any_write():
    repo = FakeRepo(workflow=False)
    with pytest.raises(MissingWorkflow, match="web UI"):
        await seed(repo, "o", "mcp-sandbox")
    assert repo.writes == []


async def test_unexpected_errors_are_not_swallowed():
    class Broken(FakeRepo):
        def _list_branches(self, a):
            raise ToolError("GitHub is temporarily unavailable.")

    with pytest.raises(ToolError, match="unavailable"):
        await seed(Broken(), "o", "mcp-sandbox")


def test_script_refuses_any_repo_except_the_sandbox(monkeypatch, capsys):
    import sys

    from scripts import seed_sandbox

    monkeypatch.setattr(sys, "argv", ["seed_sandbox.py", "--repo", "web25"])
    assert seed_sandbox.main() == 2
    assert "only seeds a repo named mcp-sandbox" in capsys.readouterr().err


class FakeApi:
    def __init__(self, comments=None):
        self.comments = list(comments or [])
        self.posts = []

    async def get_json(self, token, path, params=None):
        if path.endswith("/comments"):
            return self.comments
        return {"head": {"sha": "abc123"}}

    async def send_json(self, token, method, path, body=None):
        self.posts.append((method, path, body))
        self.comments.append(body)
        return {}


async def test_inline_comment_is_created_once_on_the_given_pr():
    from scripts.seed_sandbox import ensure_inline_comment

    api = FakeApi()
    assert await ensure_inline_comment(api, "t", "o", "mcp-sandbox", 3) == "created"
    method, path, body = api.posts[0]
    assert (method, path) == ("POST", "/repos/o/mcp-sandbox/pulls/3/comments")
    assert body["commit_id"] == "abc123" and body["path"] == NOTES and body["line"] == 1 and body["side"] == "RIGHT"
    assert await ensure_inline_comment(api, "t", "o", "mcp-sandbox", 3) == "found"
    assert len(api.posts) == 1  # second run changes nothing


async def test_inline_comment_dry_run_writes_nothing():
    from scripts.seed_sandbox import ensure_inline_comment

    api = FakeApi()
    assert await ensure_inline_comment(api, "t", "o", "mcp-sandbox", 3, dry_run=True) == "would create"
    assert api.posts == []
