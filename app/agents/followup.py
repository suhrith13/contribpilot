from app.agents.common import format_issue, format_plan, section
from app.llm import ask
from app.memory import format_comments
from app.models import FollowUpDecision
from app.safety import UNTRUSTED_NOTE, wrap_untrusted

SYSTEM = f"""You are the Follow-up agent in ContribPilot. A maintainer reviewed our pull request.
Decide whether the code must change. If yes, write change_request as clear instructions for the Coder.
Write a short, polite reply that answers questions and says what will be changed.
Leave reply empty if nothing needs saying.
{UNTRUSTED_NOTE}"""


def decide(state: dict) -> FollowUpDecision:
    """Read the compacted thread plus recent comments and choose the next step."""
    summary = state.get("thread_summary") or {}
    memory = ""
    if summary:
        memory = f"{summary['summary']}\nOpen requests: {'; '.join(summary.get('requested_changes', []))}"
    prompt = (
        section("Issue", format_issue(state))
        + section("What the PR does", format_plan(state["plan"]))
        + section("Earlier conversation (summary)", wrap_untrusted("review summary", memory) if memory else "")
        + section(
            "Recent review comments",
            wrap_untrusted("review comments", format_comments(state.get("recent_comments", []))),
        )
    )
    return ask("followup", prompt, SYSTEM, FollowUpDecision, state["contribution_id"])
