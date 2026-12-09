import json
import math
import re
from datetime import UTC, datetime
from pathlib import Path

from app import db
from app.embeddings import embed
from app.github import GitHubClient
from app.rules import ScoutRules, get_rules
from app.stores import get_redis, save_raw

PROFILE_FILE = Path("config/profile.md")
HEALTH_CACHE_SECONDS = 86400


def search_queries(rules: ScoutRules) -> list[str]:
    """One GitHub search per label: open, unassigned, no linked PR, right language."""
    return [
        f'label:"{label}" language:{rules.language} state:open type:issue no:assignee -linked:pr archived:false'
        for label in rules.issue_labels
    ]


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity between two vectors."""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norms = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norms if norms else 0.0


def days_since(timestamp: str) -> float:
    """Days between an ISO timestamp from GitHub and now."""
    moment = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return (datetime.now(UTC) - moment).total_seconds() / 86400


def bans_ai(contributing: str, rules: ScoutRules) -> bool:
    """True if the contributing guide says AI-assisted contributions are not welcome."""
    text = contributing.lower()
    return any(phrase in text for phrase in rules.ai_ban_phrases)


def repo_health(github: GitHubClient, repo: str, rules: ScoutRules) -> dict:
    """Score a repo 0..1 by recent merges and stars; score 0 means skip it (cached for a day)."""
    cache_key = f"repo_health:{repo}"
    cached = get_redis().get(cache_key)
    if cached:
        return json.loads(cached)
    details = github.get_repo(repo)
    merged = github.recent_merged_pulls(repo)
    result = {"score": 0.0, "reason": ""}
    if details["stargazers_count"] < rules.min_repo_stars:
        result["reason"] = "too few stars"
    elif not merged or days_since(merged[0]["merged_at"]) > rules.max_days_since_last_merge:
        result["reason"] = "no recent merges"
    elif bans_ai(github.get_contributing(repo), rules):
        result["reason"] = "contributing guide bans AI-assisted contributions"
    else:
        freshness = 1 - days_since(merged[0]["merged_at"]) / rules.max_days_since_last_merge
        popularity = min(1.0, math.log10(details["stargazers_count"]) / 4)
        result = {"score": round(0.7 * freshness + 0.3 * popularity, 3), "reason": "ok"}
    get_redis().set(cache_key, json.dumps(result), ex=HEALTH_CACHE_SECONDS)
    return result


FILE_MENTION = re.compile(r"[\w/.-]+\.(py|tsx|jsx|js|ts|vue|css|scss|html)\b")


def is_frontend_only(issue: dict, rules: ScoutRules) -> bool:
    """True for UI issues: a frontend title prefix, or file names that are all non-Python."""
    title = issue["title"].lower()
    if any(title.startswith(prefix) for prefix in rules.frontend_title_prefixes):
        return True
    extensions = {match.group(1) for match in FILE_MENTION.finditer(f"{issue['title']}\n{issue.get('body') or ''}")}
    return bool(extensions) and "py" not in extensions


def issue_is_usable(issue: dict, rules: ScoutRules) -> bool:
    """Skip PRs, assigned issues, unwanted labels, human-only issues and frontend-only issues."""
    labels = {label["name"].lower() for label in issue.get("labels", [])}
    if "pull_request" in issue:
        return False
    if rules.skip_assigned_issues and issue.get("assignee"):
        return False
    if labels.intersection(label.lower() for label in rules.skip_issue_labels):
        return False
    if bans_ai(f"{issue['title']}\n{issue.get('body') or ''}", rules):
        return False
    return not is_frontend_only(issue, rules)


def is_claimed(github: GitHubClient, repo: str, issue: dict, rules: ScoutRules) -> bool:
    """True if someone already asked for the issue in a comment (many projects never use 'assignee')."""
    if not issue.get("comments"):
        return False
    comments = " ".join(github.issue_comments(repo, issue["number"])).lower()
    return any(phrase in comments for phrase in rules.claim_phrases)


def save_candidate(repo: str, issue: dict, skill: float, health: float, rules: ScoutRules) -> None:
    """Insert or refresh a candidate issue with its combined score."""
    score = rules.skill_weight * skill + rules.health_weight * health
    db.execute(
        """INSERT INTO candidates (repo, issue_number, title, url, body, skill_score, health_score, score)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (repo, issue_number) DO UPDATE SET skill_score = EXCLUDED.skill_score,
           health_score = EXCLUDED.health_score, score = EXCLUDED.score""",
        (
            repo,
            issue["number"],
            issue["title"],
            issue["html_url"],
            (issue.get("body") or "")[:5000],
            skill,
            health,
            score,
        ),
    )


def run_scout(github: GitHubClient, profile: str | None = None) -> int:
    """Find issues that fit the profile in healthy repos and store them as candidates."""
    rules = get_rules().scout
    profile_vector = embed([profile or PROFILE_FILE.read_text()])[0]
    saved = 0
    for query in search_queries(rules):
        for issue in github.search_issues(query, per_page=rules.max_candidates_per_run):
            if saved >= rules.max_candidates_per_run or not issue_is_usable(issue, rules):
                continue
            repo = issue["repository_url"].split("/repos/", 1)[1]
            health = repo_health(github, repo, rules)
            if health["score"] <= 0:
                continue
            if is_claimed(github, repo, issue, rules):
                continue
            save_raw("issues", {"repo": repo, "issue": issue})
            skill = cosine(profile_vector, embed([f"{issue['title']}\n{issue.get('body') or ''}"[:2000]])[0])
            save_candidate(repo, issue, round(skill, 3), health["score"], rules)
            saved += 1
    return saved
