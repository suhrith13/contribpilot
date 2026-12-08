import difflib
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app import db
from app.agents import analyst, coder, followup, planner, reviewer
from app.mcp_client import call_tool
from app.memory import compact
from app.rules import get_rules
from app.safety import EditError, apply_edits, find_injection, security_violations, size_violations

STOPPED = {"rejected", "stopped"}


class State(TypedDict, total=False):
    contribution_id: int
    repo: str
    issue_number: int
    issue_title: str
    issue_body: str
    contributing: str
    context: list[dict]
    plan: dict
    plan_revisions: int
    plan_approved: bool
    human_feedback: str
    fork: str
    branch: str
    work_branch: str
    change: dict
    diff: str
    coder_attempts: int
    coder_outcome: str
    coder_feedback: str
    test_result: dict
    review: dict
    internal_reviews: int
    pr_decision: str
    pr_title: str
    pr_body: str
    pr_number: int
    mode: str
    change_pending: bool
    pending_reply: str
    pr_status: dict
    seen_comment_ids: list[str]
    thread_summary: dict
    recent_comments: list[dict]
    review_rounds: int
    follow_up: dict
    escalation: str
    resume_at: str
    last: str
    next: str
    steps: int
    status: str


def escalate_to_human(reason: str, resume_at: str) -> dict:
    """State update that sends the workflow to the human escalation gate."""
    return {"escalation": reason, "resume_at": resume_at}


def decide_next(state: State) -> str:
    """The supervisor's routing rules: look at the last step and its outcome, pick the next agent."""
    last = state.get("last")
    if state.get("status") in STOPPED:
        return "finish"
    if last is None:
        return "analyze"
    if last == "analyze":
        return "plan"
    if last == "plan":
        return "approve_plan"
    if last == "approve_plan":
        if not state["plan_approved"]:
            return "plan"
        return "code" if state.get("fork") else "prepare_fork"
    if last == "prepare_fork":
        return "code"
    if last == "code":
        return "start_tests" if state["coder_outcome"] == "ok" else "code"
    if last == "start_tests":
        return "wait_tests"
    if last == "wait_tests":
        return "review" if state["test_result"]["passed"] else "code"
    if last == "review":
        good_enough = state["review"]["approved"] or state["internal_reviews"] >= 2
        return "approve_pr" if good_enough else "code"
    if last == "approve_pr":
        return "publish" if state["pr_decision"] == "approve" else "code"
    if last == "publish":
        return "wait_review"
    if last == "wait_review":
        finished = state["pr_status"]["merged"] or state["pr_status"]["closed"]
        return "finish" if finished else "follow_up"
    if last == "follow_up":
        if state["follow_up"]["needs_code_change"]:
            return "code"
        return "approve_pr" if state["follow_up"]["reply"] else "wait_review"
    if last == "escalate":
        return state["resume_at"]
    raise ValueError(f"unknown step {last}")


def supervisor(state: State) -> dict:
    """Orchestrator: route to the next specialist and enforce the step limit."""
    limit = get_rules().workflow.max_graph_steps
    target = "escalate" if state.get("escalation") else decide_next(state)
    steps = state.get("steps", 0) + 1
    if steps > limit and target not in ("escalate", "finish"):
        return {"steps": 0, "next": "escalate", **escalate_to_human(f"step limit of {limit} reached", target)}
    return {"steps": steps, "next": target}


def analyze(state: State) -> dict:
    """Repo analyst: index the code, find relevant chunks, and screen the issue for injection."""
    result = analyst.analyze_issue(state["repo"], state["issue_title"], state["issue_body"])
    update = {"context": result["context"], "contributing": result["contributing"], "last": "analyze"}
    alerts = find_injection(f"{state['issue_title']}\n{state['issue_body']}\n{result['contributing']}")
    if alerts:
        update.update(escalate_to_human(f"Possible prompt injection in the issue or guide: {alerts}", "plan"))
    return update


def plan(state: State) -> dict:
    """Planner: draft or revise the plan."""
    new_plan = planner.make_plan(state)
    return {"plan": new_plan.model_dump(), "plan_revisions": state.get("plan_revisions", 0) + 1, "last": "plan"}


def approve_plan(state: State) -> dict:
    """Gate 1: the human approves, revises or rejects the plan."""
    rules = get_rules().workflow
    warning = "Low confidence plan" if state["plan"]["confidence"] < rules.min_plan_confidence else ""
    answer = interrupt({"type": "approve_plan", "plan": state["plan"], "warning": warning})
    update = {
        "human_feedback": answer.get("feedback", ""),
        "last": "approve_plan",
        "plan_approved": answer["action"] == "approve",
    }
    out_of_revisions = state["plan_revisions"] >= rules.max_plan_revisions
    if answer["action"] == "reject" or (answer["action"] == "revise" and out_of_revisions):
        update["status"] = "rejected"
    return update


def prepare_fork(state: State) -> dict:
    """Fork the repo and create the working branch (only after the plan is approved)."""
    info = call_tool("prepare_fork", contribution_id=state["contribution_id"])
    return {
        "fork": info["fork"],
        "branch": info["branch"],
        "work_branch": info["branch"],
        "mode": "new",
        "last": "prepare_fork",
    }


def make_diff(before: dict[str, str], after: dict[str, str]) -> str:
    """Unified diff of every changed file, for the reviewer and the human."""
    parts = []
    for path in sorted(after):
        old = before.get(path) or ""
        parts.extend(difflib.unified_diff(old.splitlines(True), after[path].splitlines(True), f"a/{path}", f"b/{path}"))
    return "".join(parts)


def code(state: State) -> dict:
    """Coder: write edits, check them against the guardrails, then push to our fork."""
    rules = get_rules()
    attempts = state.get("coder_attempts", 0) + 1
    update = {"coder_attempts": attempts, "last": "code"}
    if state.get("mode") == "update" and not state.get("change_pending"):
        work_branch = call_tool("start_update_branch", contribution_id=state["contribution_id"])["branch"]
        update.update({"work_branch": work_branch, "change_pending": True})
    work_branch = update.get("work_branch", state["work_branch"])
    files = {
        path: call_tool("read_file", repo=state["fork"], path=path, ref=work_branch)["text"]
        for path in state["plan"]["files_to_change"]
    }
    change = coder.write_code(state, files)
    update["change"] = change.model_dump()
    risky = security_violations(change.edits, rules.edits)
    if risky:
        return {
            **update,
            "coder_outcome": "security",
            **escalate_to_human(f"Coder produced risky edits: {risky}", "code"),
        }
    problems = size_violations(change.edits, state["plan"]["files_to_change"], rules.edits)
    try:
        updated = apply_edits({path: text for path, text in files.items() if text is not None}, change.edits)
    except EditError as error:
        problems.append(str(error))
    if problems:
        update.update({"coder_outcome": "retry", "coder_feedback": "\n".join(problems)})
        if attempts >= rules.workflow.max_coder_attempts:
            update.update(
                escalate_to_human(f"Coder could not make a valid change in {attempts} attempts: {problems}", "code")
            )
        return update
    edits = [edit.model_dump() for edit in change.edits]
    call_tool(
        "push_changes",
        contribution_id=state["contribution_id"],
        edits=edits,
        message=change.commit_message,
        branch=work_branch,
    )
    return {**update, "coder_outcome": "ok", "coder_feedback": "", "diff": make_diff(files, updated)}


def start_tests(state: State) -> dict:
    """Ask the sandbox to run the tests. Kept separate from waiting, because nodes re-run on resume."""
    call_tool("run_tests", contribution_id=state["contribution_id"], branch=state["work_branch"])
    return {"last": "start_tests"}


def wait_tests(state: State) -> dict:
    """Sleep until the sandbox reports back, then record the result."""
    result = interrupt({"type": "wait_tests", "branch": state["work_branch"]})
    update = {"test_result": result, "last": "wait_tests"}
    if not result["passed"]:
        update["coder_feedback"] = f"Tests failed:\n{result.get('output', '')[-3000:]}"
        if state["coder_attempts"] >= get_rules().workflow.max_coder_attempts:
            update.update(escalate_to_human(f"Tests still fail after {state['coder_attempts']} attempts", "code"))
    return update


def review(state: State) -> dict:
    """Reviewer: check the diff and draft the PR text; send problems back to the Coder."""
    result = reviewer.review_change(state)
    update = {"review": result.model_dump(), "internal_reviews": state.get("internal_reviews", 0) + 1, "last": "review"}
    update.update({"pr_title": result.pr_title, "pr_body": result.pr_body})
    if not result.approved:
        update["coder_feedback"] = "Reviewer found problems:\n" + "\n".join(result.problems)
    return update


def approve_pr(state: State) -> dict:
    """Gate 2: nothing is posted to GitHub until the human approves it here."""
    answer = interrupt(
        {
            "type": "approve_pr",
            "mode": state.get("mode", "new"),
            "title": state.get("pr_title", ""),
            "body": state.get("pr_body", ""),
            "diff": state.get("diff", "") if state.get("change_pending", True) else "",
            "reply": state.get("pending_reply", ""),
            "test_result": state.get("test_result", {}),
            "problems": state.get("review", {}).get("problems", []),
        }
    )
    action = answer["action"]
    update = {"last": "approve_pr", "pr_decision": action, "human_feedback": answer.get("feedback", "")}
    if action == "approve":
        for field in ("title", "body", "reply"):
            if answer.get(field):
                update[{"title": "pr_title", "body": "pr_body", "reply": "pending_reply"}[field]] = answer[field]
    if action == "changes":
        update.update({"coder_feedback": answer.get("feedback", ""), "coder_attempts": 0, "internal_reviews": 0})
    if action == "reject":
        update["status"] = "rejected"
    return update


def publish(state: State) -> dict:
    """Do exactly what the human approved: open the PR, or update it and reply."""
    contribution_id = state["contribution_id"]
    update = {
        "last": "publish",
        "mode": "update",
        "change_pending": False,
        "pending_reply": "",
        "review_rounds": state.get("review_rounds", 0),
    }
    if state.get("mode", "new") == "new":
        update["pr_number"] = call_tool(
            "open_pull_request", contribution_id=contribution_id, title=state["pr_title"], body=state["pr_body"]
        )["pr_number"]
    elif state.get("change_pending"):
        call_tool("promote_branch", contribution_id=contribution_id, work_branch=state["work_branch"])
    if state.get("pending_reply"):
        call_tool("post_reply", contribution_id=contribution_id, body=state["pending_reply"])
    return update


def wait_review(state: State) -> dict:
    """Sleep (for days if needed) until the poller brings new review activity."""
    activity = interrupt({"type": "wait_review", "pr_number": state.get("pr_number")})
    seen = state.get("seen_comment_ids", []) + [comment["id"] for comment in activity["comments"]]
    rounds = state.get("review_rounds", 0) + 1
    update = {
        "pr_status": activity,
        "seen_comment_ids": seen,
        "review_rounds": rounds,
        "recent_comments": state.get("recent_comments", []) + activity["comments"],
        "last": "wait_review",
    }
    alerts = find_injection("\n".join(comment["body"] for comment in activity["comments"]))
    if alerts:
        update.update(escalate_to_human(f"Possible prompt injection in review comments: {alerts}", "follow_up"))
    elif rounds > get_rules().workflow.max_review_rounds:
        update.update(escalate_to_human(f"More than {rounds - 1} review rounds; please take over", "follow_up"))
    return update


def follow_up(state: State) -> dict:
    """Follow-up agent: compact the thread, then decide to change code, reply, or keep waiting."""
    summary, recent = compact(state.get("thread_summary"), state.get("recent_comments", []), state["contribution_id"])
    decision = followup.decide({**state, "thread_summary": summary, "recent_comments": recent})
    update = {
        "thread_summary": summary,
        "recent_comments": recent,
        "follow_up": decision.model_dump(),
        "pending_reply": decision.reply,
        "last": "follow_up",
    }
    if decision.needs_code_change:
        update.update({"coder_feedback": decision.change_request, "coder_attempts": 0, "internal_reviews": 0})
    return update


def escalate(state: State) -> dict:
    """Escalation gate: a human decides whether to continue (with guidance) or stop."""
    answer = interrupt({"type": "escalation", "reason": state["escalation"], "resume_at": state["resume_at"]})
    update = {"escalation": "", "last": "escalate", "human_feedback": answer.get("feedback", "")}
    if answer["action"] == "stop":
        update["status"] = "stopped"
    else:
        update["coder_attempts"] = 0
    return update


def finish(state: State) -> dict:
    """Record the final outcome."""
    pr_status = state.get("pr_status") or {}
    status = (
        state.get("status") if state.get("status") in STOPPED else "merged" if pr_status.get("merged") else "closed"
    )
    db.execute(
        "UPDATE contributions SET status = %s, waiting_for = NULL, updated_at = now() WHERE id = %s",
        (status, state["contribution_id"]),
    )
    return {"status": status, "last": "finish"}


SPECIALISTS = {
    "analyze": analyze,
    "plan": plan,
    "approve_plan": approve_plan,
    "prepare_fork": prepare_fork,
    "code": code,
    "start_tests": start_tests,
    "wait_tests": wait_tests,
    "review": review,
    "approve_pr": approve_pr,
    "publish": publish,
    "wait_review": wait_review,
    "follow_up": follow_up,
    "escalate": escalate,
}


def build_graph(checkpointer):
    """Supervisor in the middle; every specialist reports back to it; finish ends the run."""
    graph = StateGraph(State)
    graph.add_node("supervisor", supervisor)
    graph.add_node("finish", finish)
    for name, node in SPECIALISTS.items():
        graph.add_node(name, node)
        graph.add_edge(name, "supervisor")
    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges("supervisor", lambda state: state["next"], [*SPECIALISTS, "finish"])
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer)
