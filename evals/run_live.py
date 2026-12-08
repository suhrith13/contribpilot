import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from app import db
from app.agents import coder, planner
from app.chunking import chunk_python_file
from app.rules import get_rules
from app.safety import EditError, apply_edits, security_violations, size_violations
from evals.coding_tasks import TASKS

RESULTS_FILE = Path("evals/results/live.json")


def context_for(task: dict) -> list[dict]:
    """The code chunks the agents would see for this task."""
    chunks = chunk_python_file(task["path"], task["code"])
    return [
        {"path": c.path, "symbol": c.symbol, "lines": f"{c.start_line}-{c.end_line}", "code": c.content} for c in chunks
    ]


def tests_pass(files: dict[str, str], test_code: str) -> bool:
    """Write the changed files plus the hidden test to a temp folder and run pytest."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for path, text in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text)
            (root / path).parent.joinpath("__init__.py").touch()
        (root / "test_hidden.py").write_text(test_code)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "test_hidden.py"], cwd=root, capture_output=True, timeout=60
        )
        return result.returncode == 0


def run_task(task: dict) -> dict:
    """Plan and code one task with the real model, then grade it with the hidden test."""
    state = {"contribution_id": None, "issue_number": 1, "issue_title": task["name"], "issue_body": task["issue"]}
    state["context"] = context_for(task)
    started = time.monotonic()
    plan = planner.make_plan(state)
    state["plan"] = plan.model_dump()
    files = {task["path"]: task["code"]}
    change = coder.write_code(state, {path: files.get(path) for path in plan.files_to_change})
    rules = get_rules().edits
    problems = security_violations(change.edits, rules) + size_violations(change.edits, plan.files_to_change, rules)
    resolved = False
    if not problems:
        try:
            resolved = tests_pass(apply_edits(files, change.edits), task["test"])
        except EditError as error:
            problems.append(str(error))
    return {
        "task": task["name"],
        "resolved": resolved,
        "problems": problems,
        "seconds": round(time.monotonic() - started, 1),
    }


def main() -> None:
    """Run every coding task and print the resolve rate, tokens and cost."""
    db.init_db()
    since = db.fetch_one("SELECT now() AS t")["t"]
    results = []
    for task in TASKS:
        try:
            results.append(run_task(task))
        except Exception as error:
            results.append({"task": task["name"], "resolved": False, "problems": [f"crashed: {error}"], "seconds": 0})
        print(results[-1])
    usage = db.fetch_one(
        """SELECT count(*) AS calls, coalesce(sum(input_tokens + output_tokens), 0) AS tokens,
           coalesce(sum(cost_usd), 0) AS cost_usd FROM llm_calls WHERE created_at >= %s""",
        (since,),
    )
    resolved = sum(result["resolved"] for result in results)
    summary = {"resolved": resolved, "total": len(results), "resolve_rate": round(resolved / len(results), 3), **usage}
    print(json.dumps(summary, default=str))
    RESULTS_FILE.write_text(json.dumps({"summary": summary, "tasks": results}, indent=2, default=str))


if __name__ == "__main__":
    main()
