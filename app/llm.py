import time
from typing import TypeVar

from langsmith import traceable
from pydantic import BaseModel
from tenacity import retry, stop_after_attempt, wait_exponential

from app import db
from app.rules import get_rules
from app.settings import get_settings

Schema = TypeVar("Schema", bound=BaseModel)


class BudgetExceeded(Exception):
    """Raised when a contribution has used up its LLM budget."""


def estimated_cost(input_tokens: int, output_tokens: int) -> float:
    """What these tokens would cost on the paid tier (the free tier actually costs $0)."""
    budget = get_rules().budget
    return (
        input_tokens * budget.input_usd_per_million_tokens + output_tokens * budget.output_usd_per_million_tokens
    ) / 1_000_000


def check_budget(contribution_id: int | None) -> None:
    """Stop the agent before it spends more than the per-contribution limit."""
    if contribution_id is None:
        return
    row = db.fetch_one("SELECT cost_usd FROM contributions WHERE id = %s", (contribution_id,))
    if row and row["cost_usd"] >= get_rules().budget.max_cost_usd_per_contribution:
        raise BudgetExceeded(f"contribution {contribution_id} reached its budget")


def record_call(
    contribution_id: int | None, agent: str, model: str, input_tokens: int, output_tokens: int, latency_ms: int
) -> None:
    """Save tokens, latency and cost for every LLM call."""
    cost = estimated_cost(input_tokens, output_tokens)
    db.execute(
        """INSERT INTO llm_calls (contribution_id, agent, model, input_tokens, output_tokens, latency_ms, cost_usd)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (contribution_id, agent, model, input_tokens, output_tokens, latency_ms, cost),
    )
    if contribution_id is not None:
        db.execute("UPDATE contributions SET cost_usd = cost_usd + %s WHERE id = %s", (cost, contribution_id))


class GeminiLLM:
    """Calls Gemini and returns a validated Pydantic object."""

    def __init__(self):
        from google import genai
        from google.genai import types

        settings = get_settings()
        self.types = types
        self.model = settings.gemini_model
        self.client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(timeout=settings.llm_timeout_seconds * 1000),
        )

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=2, max=30), reraise=True)
    def call(self, prompt: str, system: str, schema: type[Schema]):
        """One structured-output request, retried on temporary failures."""
        config = self.types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.2,
        )
        return self.client.models.generate_content(model=self.model, contents=prompt, config=config)

    def generate(
        self, agent: str, prompt: str, system: str, schema: type[Schema], contribution_id: int | None = None
    ) -> Schema:
        """Ask the model for JSON matching the schema; fail loudly if it does not match."""
        check_budget(contribution_id)
        started = time.monotonic()
        response = self.call(prompt, system, schema)
        usage = response.usage_metadata
        record_call(
            contribution_id,
            agent,
            self.model,
            usage.prompt_token_count or 0,
            usage.candidates_token_count or 0,
            int((time.monotonic() - started) * 1000),
        )
        if response.parsed is None:
            return schema.model_validate_json(response.text)
        return response.parsed


class FakeLLM:
    """Test double: returns queued answers per agent, so tests never call a real model."""

    def __init__(self, answers: dict[str, list[dict]] | None = None):
        self.answers = answers or {}
        self.prompts: list[tuple[str, str]] = []
        self.model = "fake"

    def generate(
        self, agent: str, prompt: str, system: str, schema: type[Schema], contribution_id: int | None = None
    ) -> Schema:
        """Pop the next queued answer for this agent and validate it."""
        check_budget(contribution_id)
        self.prompts.append((agent, prompt))
        record_call(contribution_id, agent, self.model, len(prompt) // 4, 50, 1)
        return schema.model_validate(self.answers[agent].pop(0))


_llm = None


def get_llm():
    """Return the configured LLM, created once."""
    global _llm
    if _llm is None:
        _llm = FakeLLM() if get_settings().llm_provider == "fake" else GeminiLLM()
    return _llm


def set_llm(llm) -> None:
    """Swap the LLM (used by tests and evals)."""
    global _llm
    _llm = llm


@traceable(run_type="llm", name="structured_llm_call")
def ask(agent: str, prompt: str, system: str, schema: type[Schema], contribution_id: int | None = None) -> Schema:
    """Single entry point every agent uses to talk to the model (traced in LangSmith)."""
    return get_llm().generate(agent, prompt, system, schema, contribution_id)
