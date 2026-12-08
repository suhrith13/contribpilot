import logging
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row

from app import db
from app.graph import build_graph
from app.jobs import RetryLater, enqueue, handler
from app.mcp_client import call_tool
from app.rules import get_rules
from app.scout import run_scout
from app.settings import get_settings
from app.stores import acquire_lock, release_lock, seen_before
from app.tools import owner_github

log = logging.getLogger("workflow")
SYSTEM_ACTIONS = {"wait_tests", "wait_review"}
HUMAN_ACTIONS = {
    "approve_plan": {"approve", "revise", "reject"},
    "approve_pr": {"approve", "changes", "reject"},
    "escalation": {"continue", "stop"},
}
_shared_checkpointer = None


def use_checkpointer(checkpointer) -> None:
    """Use a specific checkpointer (tests use an in-memory one)."""
    global _shared_checkpointer
    _shared_checkpointer = checkpointer


@contextmanager
def open_graph():
    """Compile the graph with a Postgres checkpointer, so paused runs survive restarts."""
    if _shared_checkpointer is not None:
        yield build_graph(_shared_checkpointer)
        return
    with psycopg.connect(
        get_settings().database_url, autocommit=True, prepare_threshold=0, row_factory=dict_row
    ) as conn:
        yield build_graph(PostgresSaver(conn))


def setup_checkpointer() -> None:
    """Create LangGraph's checkpoint tables once at startup."""
    with psycopg.connect(
        get_settings().database_url, autocommit=True, prepare_threshold=0, row_factory=dict_row
    ) as conn:
        PostgresSaver(conn).setup()


def thread_config(contribution_id: int) -> dict:
    """Each contribution is one LangGraph thread."""
    return {"configurable": {"thread_id": f"contribution-{contribution_id}"}, "recursion_limit": 500}


def pending_interrupt(contribution_id: int) -> dict | None:
    """What the paused workflow is waiting for, if anything."""
    with open_graph() as graph:
        snapshot = graph.get_state(thread_config(contribution_id))
    return snapshot.interrupts[0].value if snapshot.interrupts else None


def graph_values(contribution_id: int) -> dict:
    """The workflow's current state values."""
    with open_graph() as graph:
        return graph.get_state(thread_config(contribution_id)).values


def sync_status(contribution_id: int) -> None:
    """Copy 'what are we waiting for' from the graph into the contributions table for the UI."""
    waiting = pending_interrupt(contribution_id)
    values = graph_values(contribution_id)
    if waiting:
        db.execute(
            """UPDATE contributions SET status = 'waiting', waiting_for = %s, pr_number = %s, updated_at = now()
               WHERE id = %s""",
            (waiting["type"], values.get("pr_number"), contribution_id),
        )
    db.audit(
        contribution_id,
        "system",
        "graph_paused" if waiting else "graph_finished",
        {"waiting_for": waiting["type"] if waiting else None},
    )


def run_graph(contribution_id: int, graph_input) -> None:
    """Run the workflow until it pauses or ends; a lock stops two workers running it at once."""
    lock = f"contribution:{contribution_id}"
    if not acquire_lock(lock):
        raise RetryLater(f"contribution {contribution_id} is busy")
    try:
        db.execute(
            "UPDATE contributions SET status = 'running', waiting_for = NULL, updated_at = now() WHERE id = %s",
            (contribution_id,),
        )
        with open_graph() as graph:
            graph.invoke(graph_input, thread_config(contribution_id))
        sync_status(contribution_id)
    finally:
        release_lock(lock)


def open_pr_count() -> int:
    """Contributions that already have a PR and are not finished."""
    row = db.fetch_one(
        """SELECT count(*) AS n FROM contributions
           WHERE pr_number IS NOT NULL AND status NOT IN ('merged', 'closed', 'rejected', 'stopped')"""
    )
    return row["n"]


def create_contribution(candidate_id: int) -> int:
    """Turn a candidate issue into a contribution, respecting the open-PR limit."""
    if open_pr_count() >= get_rules().workflow.max_open_prs:
        raise ValueError("Open PR limit reached; finish one before starting another")
    candidate = db.fetch_one("SELECT * FROM candidates WHERE id = %s", (candidate_id,))
    if candidate is None:
        raise ValueError("Candidate not found")
    row = db.fetch_one(
        "INSERT INTO contributions (candidate_id, repo, issue_number, title) VALUES (%s, %s, %s, %s) RETURNING id",
        (candidate_id, candidate["repo"], candidate["issue_number"], candidate["title"]),
    )
    db.execute("UPDATE candidates SET status = 'started' WHERE id = %s", (candidate_id,))
    enqueue("start", {"contribution_id": row["id"]})
    return row["id"]


def check_decision(contribution_id: int, action: str) -> None:
    """Only accept a human action that matches the gate the workflow is paused at."""
    waiting = pending_interrupt(contribution_id)
    if waiting is None or waiting["type"] not in HUMAN_ACTIONS:
        raise ValueError("This contribution is not waiting for a human decision")
    if action not in HUMAN_ACTIONS[waiting["type"]]:
        raise ValueError(f"'{action}' is not valid at {waiting['type']}")


@handler("start")
def handle_start(payload: dict) -> None:
    """Begin the workflow for a new contribution."""
    contribution_id = payload["contribution_id"]
    row = db.fetch_one(
        """SELECT c.repo, c.issue_number, k.title, k.body
           FROM contributions c JOIN candidates k ON k.id = c.candidate_id WHERE c.id = %s""",
        (contribution_id,),
    )
    initial = {
        "contribution_id": contribution_id,
        "repo": row["repo"],
        "issue_number": row["issue_number"],
        "issue_title": row["title"],
        "issue_body": row["body"],
    }
    run_graph(contribution_id, initial)


@handler("resume")
def handle_resume(payload: dict) -> None:
    """Continue a paused workflow with a human decision, a test result, or review activity."""
    contribution_id = payload["contribution_id"]
    waiting = pending_interrupt(contribution_id)
    expected = payload.get("expect")
    if waiting is None or (expected and waiting["type"] != expected):
        log.info("ignoring stale resume for contribution %s", contribution_id)
        return
    db.audit(contribution_id, payload.get("actor", "system"), f"resume_{waiting['type']}", payload["value"])
    run_graph(contribution_id, Command(resume=payload["value"]))


@handler("scout")
def handle_scout(payload: dict) -> None:
    """Look for new candidate issues."""
    count = run_scout(owner_github())
    db.audit(None, "scout", "scout_run", {"saved": count})


def days_waiting(row: dict) -> float:
    """How long a contribution has been waiting."""
    return (datetime.now(UTC) - row["updated_at"]).total_seconds() / 86400


@handler("poll_reviews")
def handle_poll_reviews(payload: dict) -> None:
    """Check every open PR for new maintainer activity and wake its workflow if there is any."""
    owner = get_settings().github_owner_login.lower()
    for row in db.fetch_all("SELECT * FROM contributions WHERE waiting_for = 'wait_review'"):
        seen = set(graph_values(row["id"]).get("seen_comment_ids", []))
        activity = call_tool("get_review_comments", contribution_id=row["id"])
        new = [c for c in activity["comments"] if c["id"] not in seen and c["author"].lower() != owner]
        if new or activity["merged"] or activity["closed"]:
            value = {"merged": activity["merged"], "closed": activity["closed"], "comments": new}
            enqueue("resume", {"contribution_id": row["id"], "expect": "wait_review", "value": value})
        elif days_waiting(row) > get_rules().workflow.nudge_after_days and not seen_before(f"nudge:{row['id']}"):
            db.audit(row["id"], "system", "nudge_suggested", {"days_waiting": round(days_waiting(row), 1)})
