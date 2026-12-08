import time

from app import db, search
from app.auth import owner_token
from app.github import GitHubClient, GitHubError
from app.models import FileEdit
from app.safety import apply_edits
from app.sandbox import start_test_run
from app.stores import save_raw

MAX_SNIPPET_CHARS = 1500


def owner_github() -> GitHubClient:
    """GitHub client that acts as the signed-in owner."""
    return GitHubClient(owner_token())


def get_contribution(contribution_id: int) -> dict:
    """Load one contribution row or fail clearly."""
    row = db.fetch_one("SELECT * FROM contributions WHERE id = %s", (contribution_id,))
    if row is None:
        raise ValueError(f"contribution {contribution_id} not found")
    return row


def trim(chunks: list[dict]) -> list[dict]:
    """Keep search results small enough to send to the model."""
    return [
        {
            "path": c["path"],
            "symbol": c["symbol"],
            "lines": f"{c['start_line']}-{c['end_line']}",
            "code": c["content"][:MAX_SNIPPET_CHARS],
        }
        for c in chunks
    ]


def index_repository(repo: str) -> dict:
    """Download a repo's Python files and build its search index."""
    github = owner_github()
    branch = github.get_repo(repo)["default_branch"]
    files = github.python_files(repo, branch)
    return {"repo": repo, "branch": branch, "files": len(files), "chunks": search.index_repo(repo, files)}


def search_code(repo: str, query: str, top_k: int = 8) -> list[dict]:
    """Hybrid search (keywords + meaning, re-ranked) over an indexed repo."""
    return trim(search.hybrid_search(repo, query, top_k=top_k))


def find_symbol(repo: str, name: str) -> list[dict]:
    """Find a function or class by (fuzzy) name."""
    return trim(search.find_symbol(repo, name))


def read_file(repo: str, path: str, ref: str = "") -> dict:
    """Read one file from GitHub; text is null if it does not exist."""
    found = owner_github().get_file(repo, path, ref=ref or None)
    return {"path": path, "text": found["text"] if found else None}


def list_contributions() -> list[dict]:
    """Show every contribution and what it is waiting for."""
    rows = db.fetch_all(
        "SELECT id, repo, issue_number, title, status, waiting_for, pr_number FROM contributions ORDER BY id DESC"
    )
    return [dict(row) for row in rows]


def wait_until_ready(github: GitHubClient, fork: str, attempts: int = 10) -> None:
    """GitHub creates forks in the background; wait until the new fork answers."""
    for _ in range(attempts):
        try:
            github.get_repo(fork)
            return
        except GitHubError:
            time.sleep(3)
    raise TimeoutError(f"fork {fork} was not ready in time")


def prepare_fork(contribution_id: int) -> dict:
    """Fork the repo (once), sync it, and create the working branch."""
    github = owner_github()
    row = get_contribution(contribution_id)
    upstream = github.get_repo(row["repo"])
    fork = github.fork(row["repo"])
    wait_until_ready(github, fork)
    base = upstream["default_branch"]
    github.request("POST", f"/repos/{fork}/merge-upstream", json={"branch": base})
    branch = f"contribpilot/issue-{row['issue_number']}"
    github.create_branch(fork, branch, github.branch_sha(row["repo"], base))
    db.execute(
        "UPDATE contributions SET fork = %s, base_branch = %s, branch = %s WHERE id = %s",
        (fork, base, branch, contribution_id),
    )
    return {"fork": fork, "branch": branch, "base_branch": base}


def push_changes(contribution_id: int, edits: list[dict], message: str, branch: str) -> dict:
    """Apply exact find/replace edits and commit them to a branch on our fork (never upstream)."""
    github = owner_github()
    row = get_contribution(contribution_id)
    parsed = [FileEdit(**edit) for edit in edits]
    paths = sorted({edit.path for edit in parsed})
    current = {}
    for path in paths:
        found = github.get_file(row["fork"], path, ref=branch)
        if found:
            current[path] = found["text"]
    updated = apply_edits(current, parsed)
    for path in paths:
        github.put_file(row["fork"], path, updated[path], branch, message)
    return {"fork": row["fork"], "branch": branch, "files": paths}


def run_tests(contribution_id: int, branch: str) -> dict:
    """Start the sandbox test run for one branch of our fork."""
    row = get_contribution(contribution_id)
    runner = start_test_run(owner_github(), contribution_id, row["fork"], branch)
    return {"started": True, "runner": runner}


def get_review_comments(contribution_id: int) -> dict:
    """Return the PR's state and every review comment so far."""
    github = owner_github()
    row = get_contribution(contribution_id)
    pull = github.get_pull(row["repo"], row["pr_number"])
    comments = github.review_feedback(row["repo"], row["pr_number"])
    save_raw("reviews", {"contribution_id": contribution_id, "pull": pull, "comments": comments})
    return {"merged": bool(pull.get("merged")), "closed": pull["state"] == "closed", "comments": comments}


def open_pull_request(contribution_id: int, title: str, body: str) -> dict:
    """Open the upstream PR. Only the publish step calls this, after human approval."""
    github = owner_github()
    row = get_contribution(contribution_id)
    head = f"{row['fork'].split('/')[0]}:{row['branch']}"
    number = github.create_pull_request(row["repo"], head, row["base_branch"], title, body)
    db.execute("UPDATE contributions SET pr_number = %s WHERE id = %s", (number, contribution_id))
    return {"pr_number": number}


def post_reply(contribution_id: int, body: str) -> dict:
    """Post an approved reply on the PR conversation."""
    row = get_contribution(contribution_id)
    owner_github().comment(row["repo"], row["pr_number"], body)
    return {"posted": True}


def branch_exists(github: GitHubClient, repo: str, branch: str) -> bool:
    """True if the branch exists on GitHub."""
    try:
        github.branch_sha(repo, branch)
        return True
    except GitHubError:
        return False


def start_update_branch(contribution_id: int) -> dict:
    """Make a fresh work branch from the PR branch, so follow-up changes stay private until approved."""
    github = owner_github()
    row = get_contribution(contribution_id)
    work_branch = f"{row['branch']}-next"
    if branch_exists(github, row["fork"], work_branch):
        github.request("DELETE", f"/repos/{row['fork']}/git/refs/heads/{work_branch}")
    github.create_branch(row["fork"], work_branch, github.branch_sha(row["fork"], row["branch"]))
    return {"branch": work_branch}


def promote_branch(contribution_id: int, work_branch: str) -> dict:
    """Point the PR branch at the approved work branch, which updates the open PR."""
    github = owner_github()
    row = get_contribution(contribution_id)
    sha = github.branch_sha(row["fork"], work_branch)
    github.request("PATCH", f"/repos/{row['fork']}/git/refs/heads/{row['branch']}", json={"sha": sha, "force": True})
    return {"branch": row["branch"], "sha": sha}
