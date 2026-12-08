# ContribPilot design

## Problem

Making a first open-source contribution is slow for a new graduate: finding issues that are really open and fit
your skills, understanding an unfamiliar codebase, following each project's rules, and keeping up with a review
that can last weeks. ContribPilot automates the legwork and keeps a human in charge of everything public.

Success means merged pull requests that the author can explain line by line. That is why the agent proposes,
and the human approves.

## State and flow

One contribution is one LangGraph thread (`thread_id = contribution-<id>`). The state (`State` in `app/graph.py`)
holds the issue, retrieved code, plan, current edits and diff, test result, review, PR number, compacted review
memory, counters (`steps`, `coder_attempts`, `plan_revisions`, `review_rounds`) and the current gate.

```
supervisor ─► analyze ─► plan ─► [approve_plan] ─► prepare_fork ─► code ─► start_tests ─► [wait_tests]
     ▲                                                                ▲                         │
     │                                       (tests fail, review problems, "changes")          ▼
     │                                                                └──────── review ◄────────┘
     │                                                                             │
     └── every node returns here           [escalate] ◄── injection, risky code,   ▼
                                                           limits      [approve_pr] ─► publish ─► [wait_review] ─► follow_up
```

Square brackets are `interrupt()` points. Three kinds of pause exist:

| Pause | Who resumes it | How |
|---|---|---|
| `approve_plan`, `approve_pr`, `escalation` | The owner | UI button → `POST /contributions/{id}/decision` → job queue |
| `wait_tests` | The sandbox | GitHub Actions → signed `POST /sandbox/result` → job queue |
| `wait_review` | The poller | Scheduled tick → `poll_reviews` job → job queue |

`decide_next()` is a plain routing table: given the last step and its outcome, it returns the next node. Keeping
routing in one pure function makes the whole workflow readable in one place and unit-testable.

## Decision records

**LangGraph instead of plain Python or another framework.** The hard parts here are pausing for days, resuming
after a crash, and human approval in the middle of a run. LangGraph gives `interrupt()`, durable checkpoints and
resume with `Command(resume=...)`. A hand-written state machine would need all three rebuilt. Everything else
(search, guardrails, GitHub calls) is plain Python, because a framework adds nothing there.

**Rule-based supervisor, not an LLM router.** Which step comes next is decided by outcomes such as tests passed or
the plan approved, so an `if` chain is correct, free, instant and testable. LLMs are used where judgment is needed:
planning, coding, reviewing and reading review comments.

**Side effects go in their own nodes, before any interrupt.** LangGraph re-runs a node from the start when it
resumes. If `start_tests` and `wait_tests` were one node, resuming would dispatch the tests twice. The same applies
to `publish` and `wait_review`.

**Two approval gates, plus an escalation gate.** Approving the plan lets the agent fork the repo and push to your
own fork. Approving the PR is the only way anything reaches the upstream project. Follow-up changes go to a private
`-next` branch and are promoted to the PR branch only after approval, so the public PR never changes without you.

**Guardrails in code, not in the prompt.** Prompts ask nicely; `app/safety.py` enforces. Edits that touch CI or
packaging files, escape the repo path, or add shell, network, `eval` or `exec` calls go straight to a human.
Edits that are too large or stray from the approved plan go back to the Coder. Limits live in `config/rules.yaml`.

**Untrusted input.** Issue text, code, contributing guides and review comments are wrapped in `<untrusted>` tags
that the model is told never to obey. Text matching known injection patterns pauses the workflow for a human before
any model sees it. Even if both layers fail, the edit guardrails and the network-free sandbox still hold.

**MCP for tools, with least privilege.** Agents call `search_code`, `push_changes`, `open_pull_request` and the
others through an MCP client, so tools are a typed, separate layer. The server you can plug into Claude Desktop
exposes only read tools. Write tools exist only for the in-process agents, behind the gates.

**Postgres + pgvector for everything relational and vector.** Workflow state, checkpoints, the job queue, the audit
log, LLM call records and code embeddings live in one database. A separate vector database would add a service,
a bill and a sync problem for a few thousand chunks per repo. Neon's free plan includes pgvector and does not
expire, unlike Render's free Postgres, which is deleted after 30 days.

**Hybrid search.** Code questions mix exact names (`parse_config`) and meaning ("where are retries handled").
Full-text search uses Postgres `tsvector`, with identifiers split into words (`parseHttpConfig` → parse, http,
config) and English stemming. Vector search uses `bge-small-en-v1.5`. Reciprocal rank fusion merges both lists,
and a small cross-encoder (`ms-marco-MiniLM-L-6-v2`) re-ranks the top results. `pg_trgm` powers fuzzy symbol lookup.
Chunks follow function and class boundaries, using Python's own `ast` module, because the scope is Python-only.

**Local embedding models instead of an embedding API.** They are free, have no rate limits, are deterministic for
evals and keep the code on our server. They are small enough for Render's 512 MB instance.

**MongoDB for raw payloads.** GitHub issues, reviews and sandbox results are stored exactly as received, for
debugging and audits. Their shapes vary by event type, so a document store fits, and nothing queries them by joins.

**Redis for shared, short-lived facts.** These are the remaining GitHub API budget (read from rate-limit headers,
so every worker sees it), webhook deduplication keys, OAuth `state` values and per-contribution locks.

**Postgres job queue instead of Pub/Sub or a separate worker.** Render's free plan has no background workers. A
`jobs` table with `FOR UPDATE SKIP LOCKED` gives an at-least-once queue with retries and backoff, using a database
that already exists. A thread inside the web service drains it while the service is awake, and a scheduled GitHub
Action wakes the service every 30 minutes. Handlers are idempotent: a resume checks that the graph is still waiting
for the expected gate, so duplicates are ignored.

**Polling for reviews instead of webhooks.** GitHub only sends webhooks for repos you own or administer, and the PR
lives in someone else's repo. Polling every 30 minutes is plenty for code review.

**Sandbox in GitHub Actions.** Render can't run Docker, and running a stranger's test suite on the API server would
be unsafe. GitHub Actions is free for public repos. The workflow installs dependencies with network on, then runs
tests in a container with `--network none`, 2 GB RAM and a 15-minute timeout, then posts a signed result back.

**Signed callbacks and constant-time comparisons.** The sandbox result and the tick endpoint are
public URLs, so both need a shared secret (HMAC-SHA256 signature or header). An empty secret rejects everything.

**OAuth App with `public_repo`, not a GitHub App.** The agent must fork, push and open PRs on repos it is not
installed on, which GitHub App user tokens can't do. OAuth App tokens don't expire, so there is no refresh flow.
If GitHub rejects the token, it is deleted and the owner signs in again. The token is encrypted at rest (Fernet),
only the owner's token is stored, and our own API uses short-lived HS256 JWTs with owner/viewer roles.

**Memory compaction.** Review threads can grow long. Once a thread passes `compact_after_chars`, older comments are
folded into a summary that keeps open requests and decisions, while the last few comments stay word for word. Hard
facts (repo, PR number, branches, plan) live in typed state fields and are never summarised.

**Cost control.** Every LLM call records tokens, latency and an estimated cost (at paid-tier prices, though the
free tier costs $0). A contribution stops when it reaches `max_cost_usd_per_contribution`. Step, attempt, revision
and review-round limits stop loops.

## Model choices

| Use | Model | Why | Cost | Latency |
|---|---|---|---|---|
| Planner, Coder, Reviewer, Follow-up, memory | Gemini Flash (`gemini-flash-latest`, free tier) | Good at code, structured JSON output, free | $0 on the free tier; budget math uses $0.30 / $2.50 per million input / output tokens | Measured per call in `llm_calls`; shown in the UI and `/metrics` |
| Code embeddings | `BAAI/bge-small-en-v1.5` (384 dims, local CPU) | Free, about 70 MB, strong on retrieval benchmarks for its size | $0 | Milliseconds per chunk on CPU |
| Re-ranking | `Xenova/ms-marco-MiniLM-L-6-v2` (local CPU) | Small cross-encoder; reads query and code together | $0 | Runs on the top 30 results only |

The model name is an environment variable, so switching to a newer Flash model or to Vertex AI is a config change.

## Failure modes and responses

| Failure | Response |
|---|---|
| Server restarts mid-workflow | State is checkpointed after every node; the next resume continues from the last checkpoint |
| Two workers pick the same contribution | Redis lock per contribution; the second job is postponed, not failed |
| GitHub 5xx or 429 | Up to 4 tries with exponential backoff; stop early if the shared rate budget is low |
| Model returns invalid JSON | Pydantic validation fails; the job retries with backoff (3 attempts) |
| Coder loops or keeps failing tests | `max_coder_attempts`, then escalation to the human |
| Agent never finishes | `max_graph_steps`, then escalation |
| Sandbox callback lost | The workflow stays in `wait_tests`; the run can be re-dispatched from GitHub; duplicates are ignored |
| Free-tier service asleep | The callback retries for about 3 minutes; the scheduled tick wakes it every 30 minutes |
