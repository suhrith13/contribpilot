from app.agents.common import format_context, format_issue, section
from app.llm import ask
from app.models import Plan
from app.safety import UNTRUSTED_NOTE, wrap_untrusted

SYSTEM = f"""You are the Planner in ContribPilot, which helps a developer make small,
high-quality open-source contributions.
Write a short, concrete plan that resolves the issue.
Rules:
- Change as few files as possible. Only list files that appear in the code context, plus at most one test file.
- Prefer adding or updating a test that proves the fix.
- Never plan changes to CI, packaging or build files.
- confidence is a number from 0 to 1: how sure you are that this plan fixes the issue.
{UNTRUSTED_NOTE}"""


def make_plan(state: dict) -> Plan:
    """Ask the model for a plan, including any feedback the human gave on the last one."""
    previous = ""
    if state.get("plan"):
        previous = f"{state['plan']['summary']}\nFiles: {', '.join(state['plan']['files_to_change'])}"
    prompt = (
        section("Issue", format_issue(state))
        + section("Contributing guide", wrap_untrusted("contributing guide", state.get("contributing", "")))
        + section("Code context", format_context(state.get("context", [])))
        + section("Previous plan", previous)
        + section("Human feedback on the previous plan (follow this)", state.get("human_feedback", ""))
    )
    return ask("planner", prompt, SYSTEM, Plan, state["contribution_id"])
