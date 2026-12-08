# ContribPilot

An agent that helps you make real open-source contributions, and never posts anything without your approval.

It finds good-first issues that fit your skills in healthy Python repos, reads the codebase with hybrid search,
proposes a plan, writes the change, runs the project's tests in a sandbox, opens the pull request after you
approve it, and then follows the maintainer review for days or weeks until the PR is merged.

Everything runs on free tiers: Render (API + UI), Neon (Postgres + pgvector), Render Key Value (Redis),
MongoDB Atlas M0, Gemini API free tier, local embedding models, and GitHub Actions.

## How it works

```mermaid
flowchart TD
    P[Your skill profile] --> S[Scout agent<br/>finds fitting issues in healthy repos]
    S --> A[Repo analyst<br/>indexes code, hybrid search]
    A --> PL[Planner<br/>writes the fix plan]
    PL --> G1{Gate 1<br/>you approve the plan}
    G1 -- revise --> PL
    G1 -- approve --> C[Coder<br/>edits on your fork]
    C --> T[Sandbox<br/>repo tests in GitHub Actions, network off]
    T -- tests fail --> C
    T -- tests pass --> R[Reviewer<br/>checks diff, drafts PR]
    R --> G2{Gate 2<br/>you approve the PR}
    G2 -- changes --> C
    G2 -- approve --> PR[PR opened<br/>workflow sleeps, checkpointed]
    PR --> F[Follow-up agent<br/>woken when review arrives]
    F -- code change --> C
    F -- reply --> G2
    PR --> M[Merged or closed]
```

A LangGraph supervisor sits in the middle: every agent reports back to it, and `decide_next()` in
`app/graph.py` picks the next step. Every pause (`interrupt()`) is saved to Postgres, so a workflow can wait
weeks for a review and survive restarts. Agents reach GitHub and the code index only through an MCP server.

## Quick start (no accounts needed)

You need Docker Desktop (on Windows, with the WSL2 backend) and Git.

```bash
git clone https://github.com/suhrith13/contribpilot.git
cd contribpilot
cp .env.example .env            # Windows PowerShell: copy .env.example .env
docker compose up --build -d
docker compose exec api python -m scripts.demo
```

The demo walks one contribution from issue to merged PR with a scripted model and a pretend GitHub, printing
each gate, the diff and every tool call. The UI runs at http://localhost:5173 and the API at http://localhost:8000/docs.

## Run the tests and evals

```bash
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
docker compose up -d postgres
pytest                            # 56 tests: agents, gates, guardrails, API, MCP, jobs, OAuth, restart recovery
python -m evals.run_offline       # retrieval + guardrail evals (downloads two small local models once)
python -m evals.run_live          # 12 coding tasks with the real Gemini model (needs GEMINI_API_KEY)
```

Results go to `evals/results/`. See [EVAL_REPORT.md](EVAL_REPORT.md).

## Use it for real

1. **Gemini key**: create a free key at https://aistudio.google.com and put it in `GEMINI_API_KEY`.
2. **GitHub OAuth App**: GitHub > Settings > Developer settings > OAuth Apps. Homepage = your UI URL,
   callback = `<API URL>/auth/callback`. Put the id and secret in `.env`, and your username in `GITHUB_OWNER_LOGIN`.
   Only that user can start work or approve gates; anyone else who signs in gets read-only access.
3. **Secrets**: fill `JWT_SECRET`, `TICK_SECRET`, `SANDBOX_CALLBACK_SECRET` and `TOKEN_ENCRYPTION_KEY`
   (commands to generate them are in `.env.example`).
4. **Sandbox**: push this repo to your GitHub account (the sandbox workflow runs there). In the repo's
   Settings > Secrets > Actions add `SANDBOX_CALLBACK_SECRET` (same value as `.env`). Set `SANDBOX_MODE=github`
   and `SANDBOX_REPO=<you>/contribpilot`. The sandbox calls back to `PUBLIC_API_URL`, so it needs a public URL
   (your Render URL, or a free Cloudflare quick tunnel when running locally).
5. Edit `config/profile.md` (your skills) and `config/rules.yaml` (limits), sign in, press **Run Scout**.

## Deploy to Render (free)

1. Create free accounts: Neon (copy its Postgres URL) and MongoDB Atlas M0 (copy its URL; allow access from anywhere).
2. In Render: **New > Blueprint**, pick this repo. `render.yaml` creates the API, the static UI and a Key Value store.
3. Fill the variables Render asks for: Neon URL in `DATABASE_URL`, Atlas URL in `MONGO_URL`, the API's
   Render URL in `PUBLIC_API_URL`, the UI's Render URL in `FRONTEND_URL` and, on the UI service, `VITE_API_URL`.
4. Update the OAuth App homepage and callback URLs to the Render URLs.
5. In the GitHub repo add secrets `CONTRIBPILOT_API_URL` and `TICK_SECRET` so `tick.yml` can wake the API every
   30 minutes (poll reviews, run queued jobs) and run the Scout once a day.

Free web services sleep after 15 minutes without traffic and take about a minute to wake. That is fine here:
the work is asynchronous, the sandbox callback retries for 3 minutes, and the scheduled tick does real work.

### Rollback

Render keeps every deploy: open the API service > **Events**, pick the last good deploy and press **Rollback**.
The database schema only ever adds tables and columns (`CREATE ... IF NOT EXISTS`), so older code keeps working
against it. To roll back code in Git: `git revert <commit>` and push; Render redeploys automatically.

## Kubernetes (local, with kind)

```bash
kind create cluster
docker build -t contribpilot:local . && kind load docker-image contribpilot:local
kubectl apply -f k8s/contribpilot.yaml
kubectl -n contribpilot create secret generic contribpilot-secrets --from-env-file=.env
kubectl -n contribpilot port-forward svc/api 8000:8000
```

The API pod gets the same 512 MiB memory limit as Render's free plan, with readiness and liveness probes on `/health`.

## Using the MCP server from Claude Desktop

`python -m app.mcp_server` starts a stdio MCP server with read-only tools (`search_code`, `find_symbol`,
`read_file`, `list_contributions`). Write tools are only given to the in-process agents, behind the approval gates.

## Project layout

| Path | What it is |
|---|---|
| `app/graph.py` | LangGraph supervisor, every agent node, and the two approval gates |
| `app/agents/` | Analyst, Planner, Coder, Reviewer and Follow-up prompts |
| `app/search.py`, `app/chunking.py` | Code indexing and hybrid search (full-text + pgvector, RRF, re-rank) |
| `app/tools.py`, `app/mcp_server.py` | The tools behind the MCP server |
| `app/safety.py` | Prompt-injection screening and edit guardrails |
| `app/workflow.py`, `app/jobs.py` | Postgres job queue, run/resume logic, review poller |
| `app/main.py`, `app/auth.py` | FastAPI routes, GitHub OAuth, JWT roles |
| `config/rules.yaml` | Every business rule (limits, budgets, thresholds), enforced in code |
| `.github/workflows/` | CI, the test sandbox, and the scheduled tick |
| `frontend/` | React UI: candidates, contributions, gates, diffs, history |
| `evals/` | Offline evals (retrieval, guardrails) and live coding-task evals |

## Known limits

- Python repositories only. Test discovery is "install the package, run pytest", which fails for repos with unusual setups.
- The free Render instance has 512 MB RAM. The embedding and re-ranking models fit, but very large repos index slowly.
  Set `RERANK_ENABLED=false` if memory gets tight.
- GitHub does not send webhooks for repos you don't own, so reviews are polled every 30 minutes, not pushed.
- Gemini's free tier has low rate limits, and Google may use free-tier prompts to improve its products.
  Only public open-source code and issue text are sent.
- GitHub pauses scheduled workflows after 60 days without commits to the repo.

## What I'd do next

- Use the PR Merge Predictor as a Scout signal (predict merge chance before spending effort).
- Run the live eval on a SWE-bench Lite subset for an outside benchmark.
- Add a "nudge maintainer" draft after `nudge_after_days`, approved like any other post.
- Support JavaScript/TypeScript repos with a second sandbox image.
