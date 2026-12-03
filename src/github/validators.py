"""Input validators for values that end up inside GitHub URL paths."""

from __future__ import annotations

import re
from typing import Annotated

from typing import Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_REF = re.compile(r"^[A-Za-z0-9_./@{}+-]{1,255}$")


def _name(value: str) -> str:
    if not _NAME.match(value) or value in {".", ".."}:
        raise ValueError("invalid name")
    return value


def _path(value: str) -> str:
    if value == "":
        return value
    if "\x00" in value or "\\" in value or value.startswith("/") or len(value) > 1024:
        raise ValueError("invalid path")
    if any(seg in {"..", "."} for seg in value.split("/")):
        raise ValueError("path traversal is not allowed")
    return value


def _ref(value: str) -> str:
    if not _REF.match(value) or ".." in value or value.startswith("/") or value.endswith("/"):
        raise ValueError("invalid ref")
    return value


Owner = Annotated[str, AfterValidator(_name), Field(description="Repository owner (user or org)")]
Repo = Annotated[str, AfterValidator(_name), Field(description="Repository name")]
Path = Annotated[str, AfterValidator(_path), Field(description="Path inside the repository ('' = root)")]
Ref = Annotated[str, AfterValidator(_ref), Field(description="Branch, tag or commit SHA")]
Slug = Annotated[str, AfterValidator(_name), Field(description="Team slug or organization login")]
Number = Annotated[int, Field(ge=1, le=10_000_000, description="Issue or pull request number")]
Id = Annotated[int, Field(ge=1, le=2**63 - 1, description="GitHub database id (run, job, comment): can exceed 10 billion")]
Page = Annotated[int, Field(ge=1, le=1000, description="1-based page")]
PerPage = Annotated[int, Field(ge=1, le=100, description="Items per page (capped by server)")]
Query = Annotated[str, Field(min_length=1, max_length=256, description="Search query")]

# -- write-tool inputs --------------------------------------------------------------------
IdempotencyKey = Annotated[
    str,
    Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
        description="Unique key for this logical action. Retrying with the same key and arguments replays the result.",
    ),
]
Title = Annotated[str, Field(min_length=1, max_length=256)]
Body = Annotated[str, Field(min_length=1, max_length=65_536)]
CommitMessage = Annotated[str, Field(min_length=1, max_length=500)]
Branch = Annotated[str, AfterValidator(_ref), Field(description="Branch name")]
LabelName = Annotated[str, Field(min_length=1, max_length=50)]
LabelColor = Annotated[str, Field(pattern=r"^[0-9a-fA-F]{6}$", description="Hex color without #")]
Sha = Annotated[str, Field(pattern=r"^[0-9a-fA-F]{7,64}$")]
WorkflowId = Annotated[str, AfterValidator(_name), Field(description="Workflow file name (ci.yml) or numeric id")]
FileContent = Annotated[str, Field(max_length=10_000_000, description="UTF-8 file content")]


class ReviewComment(BaseModel):
    """One inline comment on a pull request review (GitHub: ``comments[]``): a file path, a body and a line."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=1024, description="File path in the pull request")
    body: str = Field(min_length=1, max_length=65_536)
    line: int = Field(ge=1, le=1_000_000, description="Line of the file the comment is about")
    side: Literal["LEFT", "RIGHT"] | None = Field(default=None, description="RIGHT = new code (default), LEFT = removed code")
    start_line: int | None = Field(default=None, ge=1, le=1_000_000, description="First line of a multi-line comment")
    start_side: Literal["LEFT", "RIGHT"] | None = None

    @model_validator(mode="after")
    def _check(self) -> "ReviewComment":
        _path(self.path)
        if self.start_line is not None and self.start_line >= self.line:
            raise ValueError("start_line must be before line")
        if self.start_side is not None and self.start_line is None:
            raise ValueError("start_side needs start_line")
        return self
