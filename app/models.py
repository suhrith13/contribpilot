from pydantic import BaseModel, Field


class Plan(BaseModel):
    """The Planner's proposal, shown to the human at gate 1."""

    summary: str
    files_to_change: list[str]
    steps: list[str]
    test_strategy: str
    risks: list[str] = Field(default_factory=list)
    confidence: float


class FileEdit(BaseModel):
    """Replace `find` with `replace` in one file. An empty `find` creates a new file."""

    path: str
    find: str
    replace: str


class CodeChange(BaseModel):
    """The Coder's output: a list of small, exact edits."""

    edits: list[FileEdit]
    commit_message: str
    explanation: str


class ReviewResult(BaseModel):
    """The Reviewer's verdict plus a ready-to-use PR title and description."""

    approved: bool
    problems: list[str] = Field(default_factory=list)
    pr_title: str
    pr_body: str


class ThreadSummary(BaseModel):
    """Compacted memory of a long review conversation."""

    summary: str
    requested_changes: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)


class FollowUpDecision(BaseModel):
    """What to do about new maintainer feedback."""

    needs_code_change: bool
    change_request: str = ""
    reply: str = ""
