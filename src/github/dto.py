"""Trimmed output shapes. Our own stable DTOs insulate tools from upstream changes."""

from __future__ import annotations

from typing import Any

Spec = dict[str, str]  # output_key -> dotted source path


def project(data: dict[str, Any] | None, spec: Spec) -> dict[str, Any]:
    """Pick ``spec`` fields (dotted paths) out of a GitHub object."""
    out: dict[str, Any] = {}
    for key, dotted in spec.items():
        cur: Any = data
        for part in dotted.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                break
        out[key] = cur
    return out


def untrusted_text(value: str | None, limit: int) -> dict[str, Any]:
    """Wrap user-controlled text so hosts and models can treat it as data, not instructions."""
    text = value or ""
    truncated = len(text) > limit
    return {"untrusted": True, "text": text[:limit], "truncated": truncated}


USER = {"login": "login", "id": "id", "type": "type"}

REPO: Spec = {
    "full_name": "full_name",
    "private": "private",
    "description": "description",
    "default_branch": "default_branch",
    "language": "language",
    "stars": "stargazers_count",
    "open_issues": "open_issues_count",
    "archived": "archived",
    "updated_at": "updated_at",
    "html_url": "html_url",
}
COMMIT: Spec = {
    "sha": "sha",
    "message": "commit.message",
    "author": "commit.author.name",
    "date": "commit.author.date",
    "html_url": "html_url",
}
BRANCH: Spec = {"name": "name", "sha": "commit.sha", "protected": "protected"}
TAG: Spec = {"name": "name", "sha": "commit.sha"}
RELEASE: Spec = {
    "id": "id",
    "tag": "tag_name",
    "name": "name",
    "draft": "draft",
    "prerelease": "prerelease",
    "published_at": "published_at",
    "html_url": "html_url",
}
ISSUE: Spec = {
    "number": "number",
    "title": "title",
    "state": "state",
    "author": "user.login",
    "comments": "comments",
    "created_at": "created_at",
    "updated_at": "updated_at",
    "html_url": "html_url",
}
COMMENT: Spec = {"id": "id", "author": "user.login", "created_at": "created_at"}
PULL: Spec = {
    "number": "number",
    "title": "title",
    "state": "state",
    "draft": "draft",
    "merged": "merged",
    "author": "user.login",
    "head": "head.ref",
    "base": "base.ref",
    "created_at": "created_at",
    "updated_at": "updated_at",
    "html_url": "html_url",
}
PULL_FILE: Spec = {
    "filename": "filename",
    "status": "status",
    "additions": "additions",
    "deletions": "deletions",
}
REVIEW_COMMENT: Spec = {
    "id": "id",
    "author": "user.login",
    "path": "path",
    "line": "line",
    "side": "side",
    "in_reply_to_id": "in_reply_to_id",
    "created_at": "created_at",
    "html_url": "html_url",
}
REVIEW: Spec = {"id": "id", "author": "user.login", "state": "state", "submitted_at": "submitted_at"}
RUN: Spec = {
    "id": "id",
    "name": "name",
    "event": "event",
    "status": "status",
    "conclusion": "conclusion",
    "branch": "head_branch",
    "sha": "head_sha",
    "created_at": "created_at",
    "html_url": "html_url",
}
JOB: Spec = {
    "id": "id",
    "name": "name",
    "status": "status",
    "conclusion": "conclusion",
    "started_at": "started_at",
    "completed_at": "completed_at",
}
TEAM: Spec = {"slug": "slug", "name": "name", "description": "description", "privacy": "privacy"}
TREE_ENTRY: Spec = {"path": "path", "type": "type", "size": "size", "sha": "sha"}
CODE_HIT: Spec = {"path": "path", "repository": "repository.full_name", "html_url": "html_url"}
