from app.agents.common import format_issue, format_plan, section
from app.llm import ask
from app.models import CodeChange
from app.safety import UNTRUSTED_NOTE, wrap_untrusted

SYSTEM = f"""You are the Coder in ContribPilot. Implement the approved plan as exact find/replace edits.
Rules:
- `find` must be copied exactly from the current file (same spaces and line breaks) and must appear only once.
- Keep `find` short: just enough lines to be unique.
- To create a new file, use an empty `find` and put the whole file in `replace`.
- Only edit files listed in the plan. Keep the change minimal and match the project's style.
- Never edit CI, packaging or build files. Never add network calls, shell commands, eval or exec.
{UNTRUSTED_NOTE}"""


def format_files(files: dict[str, str | None]) -> str:
    """Show the current content of every file the plan touches."""
    parts = []
    for path, text in files.items():
        parts.append(f"### {path}\n" + (text if text is not None else "(file does not exist yet)"))
    return wrap_untrusted("current files", "\n\n".join(parts))


def write_code(state: dict, files: dict[str, str | None]) -> CodeChange:
    """Ask the model for edits, passing along test failures and review feedback."""
    prompt = (
        section("Issue", format_issue(state))
        + section("Approved plan", format_plan(state["plan"]))
        + section("Current files", format_files(files))
        + section(
            "Fix these problems from the last attempt",
            wrap_untrusted("feedback", state.get("coder_feedback", "")) if state.get("coder_feedback") else "",
        )
        + section("Human instructions (follow this)", state.get("human_feedback", ""))
    )
    return ask("coder", prompt, SYSTEM, CodeChange, state["contribution_id"])
