from app.llm import ask
from app.models import ThreadSummary
from app.rules import get_rules
from app.safety import UNTRUSTED_NOTE, wrap_untrusted

SYSTEM = f"""You compress a pull request review conversation so it fits in a small memory.
Keep every requested change that is not done yet, every decision, and who asked for what.
Drop greetings, thanks and repeated text.
{UNTRUSTED_NOTE}"""


def thread_size(comments: list[dict]) -> int:
    """Total characters in a list of comments."""
    return sum(len(comment["body"]) for comment in comments)


def format_comments(comments: list[dict]) -> str:
    """One line header per comment, then its text."""
    return "\n\n".join(f"[{comment['author']}] {comment['body']}" for comment in comments)


def compact(summary: dict | None, comments: list[dict], contribution_id: int) -> tuple[dict | None, list[dict]]:
    """Keep recent comments word for word; fold older ones into the summary once the thread is long."""
    rules = get_rules().memory
    if thread_size(comments) <= rules.compact_after_chars:
        return summary, comments
    older, recent = comments[: -rules.keep_recent_comments], comments[-rules.keep_recent_comments :]
    previous = summary["summary"] if summary else ""
    prompt = (
        f"Existing summary:\n{previous or '(none)'}\n\n"
        f"Older comments to fold in:\n{wrap_untrusted('review comments', format_comments(older))}"
    )
    new_summary = ask("memory", prompt, SYSTEM, ThreadSummary, contribution_id)
    return new_summary.model_dump(), recent
