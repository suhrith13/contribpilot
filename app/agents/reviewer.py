from app.agents.common import format_issue, format_plan, section
from app.llm import ask
from app.models import ReviewResult
from app.safety import UNTRUSTED_NOTE, wrap_untrusted

SYSTEM = f"""You are the Reviewer in ContribPilot. Check a change before a human sees it.
Approve only if the diff is minimal, fixes the issue, follows the approved plan and the contributing guide,
and includes or updates a test where that makes sense. List concrete problems otherwise.
Also write the pull request:
- pr_title: short and specific.
- pr_body: what changed and why, how it was tested, "Fixes #<issue number>",
  and one line saying the change was prepared with AI assistance and reviewed by the author.
{UNTRUSTED_NOTE}"""


def review_change(state: dict) -> ReviewResult:
    """Ask the model to review the diff and draft the PR text."""
    tests = state.get("test_result", {})
    prompt = (
        section("Issue", format_issue(state))
        + section("Approved plan", format_plan(state["plan"]))
        + section("Contributing guide", wrap_untrusted("contributing guide", state.get("contributing", "")))
        + section("Diff", wrap_untrusted("diff", state.get("diff", "")))
        + section("Test result", f"passed={tests.get('passed')}\n{tests.get('output', '')[-1500:]}")
    )
    return ask("reviewer", prompt, SYSTEM, ReviewResult, state["contribution_id"])
