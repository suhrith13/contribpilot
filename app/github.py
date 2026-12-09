import base64
import io
import tarfile
import time

import httpx
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from app.rules import get_rules
from app.settings import get_settings
from app.stores import get_redis

RATE_KEY = "github:rate_remaining"
RESET_KEY = "github:rate_reset"


class GitHubError(Exception):
    """Raised when GitHub returns an error we should not retry."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class RateLimited(GitHubError):
    """Raised when our remaining GitHub request budget is too low."""


def is_retryable(error: BaseException) -> bool:
    """Retry network failures, rate-limit responses and GitHub server errors."""
    if isinstance(error, httpx.TransportError):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in (429, 500, 502, 503, 504)
    return False


class GitHubClient:
    """Small wrapper around the GitHub REST API with retries and a rate budget."""

    def __init__(self, token: str = "", http: httpx.Client | None = None):
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.http = http or httpx.Client(
            base_url=get_settings().github_api_url, headers=headers, timeout=20, follow_redirects=True
        )

    def check_budget(self) -> None:
        """Stop before we run out of GitHub requests for this hour."""
        redis = get_redis()
        remaining = redis.get(RATE_KEY)
        reset_at = float(redis.get(RESET_KEY) or 0)
        if remaining is not None and int(remaining) < get_rules().budget.min_github_rate_budget:
            if reset_at > time.time():
                raise RateLimited(429, f"GitHub budget low, resets at {int(reset_at)}")

    def remember_budget(self, response: httpx.Response) -> None:
        """Store the main (core) rate-limit budget; search has its own small per-minute limit, so skip it."""
        if response.headers.get("x-ratelimit-resource", "core") != "core":
            return
        if "x-ratelimit-remaining" in response.headers:
            redis = get_redis()
            redis.set(RATE_KEY, response.headers["x-ratelimit-remaining"])
            redis.set(RESET_KEY, response.headers.get("x-ratelimit-reset", "0"))

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        """Send one request, retrying temporary failures with backoff."""
        self.check_budget()
        retrying = Retrying(
            retry=retry_if_exception(is_retryable),
            stop=stop_after_attempt(4),
            wait=wait_exponential(multiplier=1, max=20),
            reraise=True,
        )
        for attempt in retrying:
            with attempt:
                response = self.http.request(method, path, **kwargs)
                self.remember_budget(response)
                if response.status_code in (429, 500, 502, 503, 504):
                    response.raise_for_status()
        if response.status_code >= 400:
            raise GitHubError(response.status_code, f"{method} {path} failed: {response.text[:300]}")
        return response

    def get_json(self, path: str, **params) -> dict | list:
        """GET a path and return its JSON body."""
        return self.request("GET", path, params=params).json()

    def get_user(self) -> dict:
        """Return the signed-in user."""
        return self.get_json("/user")

    def search_issues(self, query: str, per_page: int = 30) -> list[dict]:
        """Search issues across GitHub."""
        return self.get_json("/search/issues", q=query, per_page=per_page, sort="updated")["items"]

    def issue_comments(self, repo: str, number: int) -> list[str]:
        """Return the text of every comment on an issue."""
        return [
            comment.get("body") or ""
            for comment in self.get_json(f"/repos/{repo}/issues/{number}/comments", per_page=100)
        ]

    def get_repo(self, repo: str) -> dict:
        """Return repository details such as stars and default branch."""
        return self.get_json(f"/repos/{repo}")

    def recent_merged_pulls(self, repo: str) -> list[dict]:
        """Return recently closed pull requests that were merged."""
        pulls = self.get_json(f"/repos/{repo}/pulls", state="closed", sort="updated", direction="desc", per_page=20)
        return [pull for pull in pulls if pull.get("merged_at")]

    def get_file(self, repo: str, path: str, ref: str | None = None) -> dict | None:
        """Return a file's decoded text and sha, or None if it does not exist."""
        params = {"ref": ref} if ref else {}
        try:
            data = self.get_json(f"/repos/{repo}/contents/{path}", **params)
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        return {"text": base64.b64decode(data["content"]).decode("utf-8", "replace"), "sha": data["sha"]}

    def get_contributing(self, repo: str) -> str:
        """Return the repo's contributing guide, or an empty string."""
        for path in ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md"):
            found = self.get_file(repo, path)
            if found:
                return found["text"]
        return ""

    def python_files(self, repo: str, ref: str) -> dict[str, str]:
        """Download the repo tarball once and return every .py file by path."""
        response = self.request("GET", f"/repos/{repo}/tarball/{ref}")
        files = {}
        with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as archive:
            for member in archive.getmembers():
                if member.isfile() and member.name.endswith(".py") and member.size < 200_000:
                    path = member.name.split("/", 1)[1]
                    files[path] = archive.extractfile(member).read().decode("utf-8", "replace")
        return files

    def branch_sha(self, repo: str, branch: str) -> str:
        """Return the latest commit sha of a branch."""
        return self.get_json(f"/repos/{repo}/git/ref/heads/{branch}")["object"]["sha"]

    def fork(self, repo: str) -> str:
        """Fork a repo into the signed-in account and return the fork's full name."""
        data = self.request("POST", f"/repos/{repo}/forks", json={"default_branch_only": True}).json()
        return data["full_name"]

    def create_branch(self, repo: str, branch: str, sha: str) -> None:
        """Create a branch pointing at a commit, ignoring 'already exists'."""
        try:
            self.request("POST", f"/repos/{repo}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": sha})
        except GitHubError as error:
            if error.status != 422 or "already exists" not in str(error):
                raise

    def put_file(self, repo: str, path: str, text: str, branch: str, message: str) -> None:
        """Create or update one file on a branch as a commit."""
        existing = self.get_file(repo, path, ref=branch)
        body = {"message": message, "branch": branch, "content": base64.b64encode(text.encode()).decode()}
        if existing:
            body["sha"] = existing["sha"]
        self.request("PUT", f"/repos/{repo}/contents/{path}", json=body)

    def create_pull_request(self, repo: str, head: str, base: str, title: str, body: str) -> int:
        """Open a pull request and return its number."""
        payload = {"title": title, "head": head, "base": base, "body": body, "maintainer_can_modify": True}
        return self.request("POST", f"/repos/{repo}/pulls", json=payload).json()["number"]

    def get_pull(self, repo: str, number: int) -> dict:
        """Return a pull request, including whether it was merged."""
        return self.get_json(f"/repos/{repo}/pulls/{number}")

    def review_feedback(self, repo: str, number: int) -> list[dict]:
        """Return reviews, inline comments and conversation comments as one list."""
        items = []
        for review in self.get_json(f"/repos/{repo}/pulls/{number}/reviews"):
            if review.get("body"):
                items.append(
                    {"id": f"review-{review['id']}", "author": review["user"]["login"], "body": review["body"]}
                )
        for comment in self.get_json(f"/repos/{repo}/pulls/{number}/comments"):
            items.append(
                {
                    "id": f"inline-{comment['id']}",
                    "author": comment["user"]["login"],
                    "body": f"{comment['path']}: {comment['body']}",
                }
            )
        for comment in self.get_json(f"/repos/{repo}/issues/{number}/comments"):
            items.append(
                {"id": f"comment-{comment['id']}", "author": comment["user"]["login"], "body": comment["body"]}
            )
        return items

    def comment(self, repo: str, number: int, body: str) -> None:
        """Post a comment on an issue or pull request."""
        self.request("POST", f"/repos/{repo}/issues/{number}/comments", json={"body": body})

    def dispatch_workflow(self, repo: str, workflow: str, ref: str, inputs: dict) -> None:
        """Start a GitHub Actions workflow that has a workflow_dispatch trigger."""
        self.request(
            "POST", f"/repos/{repo}/actions/workflows/{workflow}/dispatches", json={"ref": ref, "inputs": inputs}
        )
