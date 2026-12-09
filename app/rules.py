from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

from app.settings import get_settings


class ScoutRules(BaseModel):
    issue_labels: list[str]
    language: str
    max_candidates_per_run: int
    min_repo_stars: int
    max_days_since_last_merge: int
    skip_assigned_issues: bool
    skip_issue_labels: list[str]
    ai_ban_phrases: list[str]
    claim_phrases: list[str]
    frontend_title_prefixes: list[str]
    skill_weight: float
    health_weight: float


class WorkflowRules(BaseModel):
    max_open_prs: int
    max_plan_revisions: int
    max_coder_attempts: int
    max_review_rounds: int
    max_graph_steps: int
    min_plan_confidence: float
    nudge_after_days: int


class EditRules(BaseModel):
    max_files_changed: int
    max_lines_changed: int
    protected_paths: list[str]
    forbidden_code_patterns: list[str]


class MemoryRules(BaseModel):
    compact_after_chars: int
    keep_recent_comments: int


class BudgetRules(BaseModel):
    max_cost_usd_per_contribution: float
    input_usd_per_million_tokens: float
    output_usd_per_million_tokens: float
    min_github_rate_budget: int


class SearchRules(BaseModel):
    top_k: int
    candidates_per_retriever: int
    rrf_k: int


class Rules(BaseModel):
    """All business rules from config/rules.yaml, validated on load."""

    scout: ScoutRules
    workflow: WorkflowRules
    edits: EditRules
    memory: MemoryRules
    budget: BudgetRules
    search: SearchRules


def load_rules(path: str) -> Rules:
    """Read and validate a rules file."""
    return Rules(**yaml.safe_load(Path(path).read_text()))


@lru_cache
def get_rules() -> Rules:
    """Return the rules used by the running app."""
    return load_rules(get_settings().rules_path)
