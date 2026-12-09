import base64
from datetime import UTC, datetime, timedelta

import httpx

from app import db, scout
from app.github import GitHubClient
from app.memory import compact
from app.rules import get_rules

RECENT = (datetime.now(UTC) - timedelta(days=3)).isoformat()
OLD = (datetime.now(UTC) - timedelta(days=400)).isoformat()


def issue(repo: str, number: int, title: str, **extra) -> dict:
    return {
        "number": number,
        "title": title,
        "body": "Parsing config files fails on empty lines.",
        "html_url": f"https://github.com/{repo}/issues/{number}",
        "repository_url": f"https://api.github.com/repos/{repo}",
        "labels": [{"name": "good first issue"}],
        "assignee": None,
        **extra,
    }


def fake_github() -> GitHubClient:
    """A tiny fake GitHub with one healthy repo, one stale repo and one repo that bans AI."""
    repos = {
        "good/repo": (500, RECENT, ""),
        "stale/repo": (500, OLD, ""),
        "noai/repo": (500, RECENT, "We do not use AI. No AI-generated code."),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/search/issues":
            items = [
                issue("good/repo", 1, "Fix config parser"),
                issue("stale/repo", 2, "Old"),
                issue("noai/repo", 3, "No AI"),
                issue("good/repo", 4, "Taken", assignee={"login": "x"}),
            ]
            return httpx.Response(200, json={"items": items})
        repo = "/".join(path.split("/")[2:4])
        stars, merged_at, guide = repos[repo]
        if path.endswith("/pulls"):
            return httpx.Response(200, json=[{"merged_at": merged_at}])
        if "/contents/" in path:
            if path.endswith("/CONTRIBUTING.md") and guide:
                return httpx.Response(200, json={"content": base64.b64encode(guide.encode()).decode(), "sha": "s"})
            return httpx.Response(404)
        return httpx.Response(200, json={"stargazers_count": stars, "default_branch": "main"})

    return GitHubClient(http=httpx.Client(base_url="https://api.github.test", transport=httpx.MockTransport(handler)))


def test_scout_keeps_only_healthy_unassigned_issues():
    get_rules().scout.issue_labels = ["good first issue"]
    get_rules().scout.ai_ban_phrases = ["no ai-generated"]
    saved = scout.run_scout(fake_github(), profile="python config parsing")
    rows = db.fetch_all("SELECT repo, issue_number, score FROM candidates")
    assert saved == 1
    assert [(row["repo"], row["issue_number"]) for row in rows] == [("good/repo", 1)]
    assert rows[0]["score"] > 0


def test_short_threads_are_not_compacted(fake_llm):
    comments = [{"id": "1", "author": "m", "body": "short"}]
    assert compact(None, comments, None) == (None, comments)
    assert fake_llm.prompts == []


def test_long_threads_keep_recent_comments_and_summarise_the_rest(fake_llm):
    get_rules().memory.compact_after_chars = 100
    get_rules().memory.keep_recent_comments = 2
    fake_llm.answers = {
        "memory": [{"summary": "Asked to rename x", "requested_changes": ["rename x"], "decisions": []}]
    }
    comments = [{"id": str(i), "author": "m", "body": "please rename x " * 5} for i in range(5)]
    summary, recent = compact(None, comments, None)
    assert summary["requested_changes"] == ["rename x"]
    assert [comment["id"] for comment in recent] == ["3", "4"]


def scout_rules():
    rules = get_rules().scout
    rules.ai_ban_phrases = ["reserved for human contributors"]
    return rules


def test_issues_reserved_for_humans_are_skipped():
    reserved = issue("good/repo", 9, "Fix x", body="Reserved for human contributors. Comment to claim it.")
    assert scout.issue_is_usable(reserved, scout_rules()) is False


def test_survey_and_pinned_threads_are_skipped():
    survey = issue(
        "good/repo", 10, "Send us your device data", labels=[{"name": "help wanted"}, {"name": "never_stale"}]
    )
    assert scout.issue_is_usable(survey, scout_rules()) is False


def test_frontend_only_issues_are_skipped():
    rules = scout_rules()
    assert scout.issue_is_usable(issue("a/b", 1, "fix(frontend): button colour"), rules) is False
    assert scout.issue_is_usable(issue("a/b", 2, "Crash", body="Error in src/App.tsx and src/api.ts"), rules) is False
    assert scout.issue_is_usable(issue("a/b", 3, "Crash", body="Error in app/cli.py, see ui/App.tsx"), rules) is True


def test_issue_claimed_in_a_comment_is_skipped():
    comments = [{"body": "Hi! I'd like to work on this, could you assign it to me?"}]
    github = GitHubClient(
        http=httpx.Client(
            base_url="https://api.github.test",
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=comments)),
        )
    )
    rules = scout_rules()
    assert scout.is_claimed(github, "a/b", issue("a/b", 4, "Bug", comments=1), rules) is True
    assert scout.is_claimed(github, "a/b", issue("a/b", 5, "Bug", comments=0), rules) is False
