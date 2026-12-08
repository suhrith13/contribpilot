from app.safety import wrap_untrusted


def format_context(chunks: list[dict]) -> str:
    """Show retrieved code chunks with their file, symbol and line numbers."""
    parts = [f"### {chunk['path']} :: {chunk['symbol']} (lines {chunk['lines']})\n{chunk['code']}" for chunk in chunks]
    return wrap_untrusted("repository code", "\n\n".join(parts))


def format_issue(state: dict) -> str:
    """The issue text, marked as untrusted."""
    return wrap_untrusted("issue", f"#{state['issue_number']}: {state['issue_title']}\n\n{state['issue_body']}")


def format_plan(plan: dict) -> str:
    """Render an approved plan for the next agent."""
    steps = "\n".join(f"{number}. {step}" for number, step in enumerate(plan["steps"], start=1))
    files = ", ".join(plan["files_to_change"])
    return f"Summary: {plan['summary']}\nFiles: {files}\nSteps:\n{steps}\nTesting: {plan['test_strategy']}"


def section(title: str, body: str) -> str:
    """A titled block of prompt text, skipped when empty."""
    return f"## {title}\n{body}\n\n" if body else ""
