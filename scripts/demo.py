from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app import db, graph
from app.agents import analyst
from app.llm import FakeLLM, set_llm

REPO_FILES = {"textkit/slug.py": "def make_slug(title):\n    return title.lower()\n"}
ISSUE = {
    "repo": "demo/textkit",
    "issue_number": 7,
    "issue_title": "Slugs should use dashes",
    "issue_body": "`make_slug('Hello World')` returns 'hello world'.",
}
ANSWERS = {
    "planner": [
        {
            "summary": "Replace spaces with dashes in make_slug and add a test.",
            "files_to_change": ["textkit/slug.py"],
            "steps": ["Change make_slug to replace spaces with '-'"],
            "test_strategy": "Unit test for 'Hello World' -> 'hello-world'",
            "confidence": 0.85,
        }
    ],
    "coder": [
        {
            "edits": [
                {
                    "path": "textkit/slug.py",
                    "find": "return title.lower()",
                    "replace": "return title.lower().replace(' ', '-')",
                }
            ],
            "commit_message": "Use dashes in slugs",
            "explanation": "Spaces become dashes.",
        }
    ],
    "reviewer": [
        {"approved": True, "pr_title": "Use dashes in slugs", "pr_body": "Fixes #7\n\nPrepared with AI help."}
    ],
    "followup": [{"needs_code_change": False, "reply": "Thanks for the quick review!"}],
}


def fake_tool(tool_name: str, **args):
    """Pretend GitHub: answers every tool call from memory, so the demo needs no accounts."""
    print(f"   tool -> {tool_name}")
    code = REPO_FILES["textkit/slug.py"]
    answers = {
        "index_repository": {"chunks": 1},
        "search_code": [{"path": "textkit/slug.py", "symbol": "make_slug", "lines": "1-2", "code": code}],
        "find_symbol": [],
        "read_file": {"path": args.get("path"), "text": REPO_FILES.get(args.get("path"))},
        "prepare_fork": {"fork": "you/textkit", "branch": "contribpilot/issue-7", "base_branch": "main"},
        "push_changes": {"files": ["textkit/slug.py"]},
        "run_tests": {"started": True},
        "open_pull_request": {"pr_number": 101},
        "post_reply": {"posted": True},
    }
    return answers[tool_name]


def show(app, config) -> dict | None:
    """Print what the workflow is waiting for."""
    snapshot = app.get_state(config)
    if not snapshot.interrupts:
        print(f"\n== finished with status: {snapshot.values.get('status')}")
        return None
    waiting = snapshot.interrupts[0].value
    print(f"\n== paused at: {waiting['type']}")
    if waiting["type"] == "approve_plan":
        print(f"   plan: {waiting['plan']['summary']}")
    if waiting["type"] == "approve_pr" and waiting["diff"]:
        print(waiting["diff"])
    if waiting.get("reply"):
        print(f"   reply to post: {waiting['reply']}")
    return waiting


def main() -> None:
    """Walk one contribution from issue to merged PR, answering each gate automatically."""
    db.init_db()
    set_llm(FakeLLM(ANSWERS))
    graph.call_tool = fake_tool
    analyst.call_tool = fake_tool
    candidate = db.fetch_one(
        "INSERT INTO candidates (repo, issue_number, title, url) VALUES ('demo/textkit', 7, 'demo', 'x') "
        "ON CONFLICT (repo, issue_number) DO UPDATE SET title = 'demo' RETURNING id"
    )
    row = db.fetch_one(
        "INSERT INTO contributions (candidate_id, repo, issue_number) VALUES (%s, 'demo/textkit', 7) RETURNING id",
        (candidate["id"],),
    )
    app = graph.build_graph(InMemorySaver())
    config = {"configurable": {"thread_id": f"demo-{row['id']}"}}
    app.invoke({"contribution_id": row["id"], **ISSUE}, config)
    replies = [
        {"action": "approve"},
        {"passed": True, "output": "2 passed"},
        {"action": "approve"},
        {"merged": False, "closed": False, "comments": [{"id": "c1", "author": "maintainer", "body": "LGTM, thanks!"}]},
        {"action": "approve"},
        {"merged": True, "closed": True, "comments": []},
    ]
    for reply in replies:
        if show(app, config) is None:
            break
        print(f"   answering with: {reply}")
        app.invoke(Command(resume=reply), config)
    show(app, config)


if __name__ == "__main__":
    main()
