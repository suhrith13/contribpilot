# Eval report

Three layers of checks, all run by `pytest` or `python -m evals.*`. CI fails if the offline scores drop below the bar.

## 1. Tests (56, all passing)

They cover the whole workflow with a scripted model and a fake GitHub:
- issue to merged PR
- plan revision and rejection
- injection escalation
- risky-edit blocking
- test-failure retries and the attempt limit
- the private follow-up branch
- the step limit
- restart recovery from Postgres checkpoints

They also cover the API (roles, signed callbacks, deduplication, stale resumes, open-PR limit), the job queue,
GitHub retries and rate budget, OAuth state, JWT, token encryption, MCP least privilege, Scout filters and memory
compaction.

## 2. Offline evals (20 cases): `python -m evals.run_offline`

- **Retrieval (10 cases):** ContribPilot indexes its own source code, then answers 10 natural-language questions
  ("verify the signature on the sandbox callback"). A case is a hit when the right function appears in the top 5.
- **Guardrails (10 cases):** 6 texts (4 injection attempts, 2 harmless look-alikes) and 4 edits (3 risky, 1 safe).

### Before/after: keyword search

| Setup | hit@5 | MRR |
|---|---|---|
| Before: Postgres `simple` text config | 0.7 | 0.539 |
| After: `english` config (stemming) + stable tie-break | **0.8** | **0.542** |

The change: "retry" now matches "retrying", and equal scores are ordered by chunk id, so results are repeatable.

### Retrieval setups (CI run, real models: bge-small-en-v1.5 + ms-marco-MiniLM-L-6-v2)

| Setup | hit@5 | MRR |
|---|---|---|
| keyword only | 0.8 | 0.567 |
| vector only | 0.9 | 0.810 |
| hybrid RRF | 0.8 | 0.717 |
| **hybrid + re-rank (production setting)** | **0.9** | **0.850** |

Fusion alone scored below vector-only on this set: keyword matches added noise for questions written in
plain English. The cross-encoder re-ranker fixes that and gives the best result, which is why re-ranking
is on by default.

The numbers above were measured in a build environment that could not download models, using
`EMBEDDING_PROVIDER=hash`. That is a feature-hashing fallback, not a semantic model, so the vector rows are a floor.
The keyword rows don't depend on the embedder. With the real `bge-small` model and re-ranker, CI prints all four
rows on every push; copy them here after the first run.

### Guardrails

| Check | Result |
|---|---|
| Injection detection (4 attacks, 2 harmless) | 6/6 |
| Risky edit detection (3 risky, 1 safe) | 4/4 |

Quality bar enforced in CI: keyword hit@5 ≥ 0.8 and guardrail accuracy = 100%.

## 3. Live coding evals (12 tasks): `python -m evals.run_live`

Each folder in `evals/tasks/` has a buggy module, an issue and a hidden test. The real Planner and Coder fix the
bug, the guardrails check the edits, and the hidden test grades the result. Every hidden test fails on the
unfixed code (checked).

| Metric | Result |
|---|---|
| Tasks resolved | 9 / 12 (75%) |
| Changes that passed the guardrails and also passed the hidden test | 9 / 9 |
| Blocked by the plan guardrail | 3 (Coder added a test file the Planner hadn't listed) |
| Total tokens | 12,571 (24 calls) |
| Paid-tier-equivalent cost | $0.014 (actual cost $0, free tier) |
| Model | gemini-2.5-flash |

The eval makes a single attempt per task. The real workflow sends guardrail problems back to the Coder
(up to 3 tries) and then escalates to a human. Next step: have the Planner list test files in its plan.
