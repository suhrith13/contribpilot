import hashlib
import hmac

from app.github import GitHubClient
from app.jobs import enqueue
from app.settings import get_settings


def sign(body: bytes) -> str:
    """HMAC-SHA256 signature in the same format GitHub uses for webhooks."""
    digest = hmac.new(get_settings().sandbox_callback_secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def signature_is_valid(body: bytes, signature: str) -> bool:
    """Compare signatures in constant time; with no secret configured, accept nothing."""
    if not get_settings().sandbox_callback_secret:
        return False
    return hmac.compare_digest(sign(body), signature or "")


def start_test_run(github: GitHubClient, contribution_id: int, fork: str, branch: str) -> str:
    """Ask the sandbox to run the repo's tests on our branch; the result arrives later."""
    settings = get_settings()
    if settings.sandbox_mode == "fake":
        enqueue(
            "resume",
            {"contribution_id": contribution_id, "value": {"passed": True, "output": "fake sandbox: all tests passed"}},
        )
        return "fake"
    github.dispatch_workflow(
        settings.sandbox_repo,
        settings.sandbox_workflow,
        "main",
        {
            "contribution_id": str(contribution_id),
            "repo": fork,
            "branch": branch,
            "callback_url": f"{settings.public_api_url}/sandbox/result",
        },
    )
    return "github-actions"
