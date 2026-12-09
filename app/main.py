import hmac
import json
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app import db, workflow
from app.auth import create_jwt, current_user, exchange_code, login_url, require_owner, save_user
from app.github import GitHubClient
from app.jobs import enqueue, run_pending
from app.logs import setup_logging
from app.sandbox import signature_is_valid
from app.settings import get_settings
from app.stores import save_raw, seen_before

UI_STATE_FIELDS = [
    "plan",
    "diff",
    "test_result",
    "review",
    "pr_title",
    "pr_body",
    "pr_number",
    "thread_summary",
    "recent_comments",
    "escalation",
    "coder_attempts",
    "plan_revisions",
    "review_rounds",
    "mode",
    "status",
]
stop_worker = threading.Event()


def worker_loop() -> None:
    """Background worker: keep running queued jobs while the service is awake."""
    while not stop_worker.is_set():
        ran = run_pending(max_jobs=5)
        stop_worker.wait(1 if ran else 5)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Prepare logging and the database, then start the job worker."""
    setup_logging()
    db.init_db()
    workflow.setup_checkpointer()
    if get_settings().run_background_worker:
        threading.Thread(target=worker_loop, daemon=True).start()
    yield
    stop_worker.set()


app = FastAPI(title="ContribPilot", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_url],
    allow_methods=["*"],
    allow_headers=["*"],
)


class Decision(BaseModel):
    action: str
    feedback: str = ""
    title: str = ""
    body: str = ""
    reply: str = ""


class SandboxResult(BaseModel):
    contribution_id: int
    run_id: str
    passed: bool
    output: str = ""


@app.get("/health")
def health() -> dict:
    """Liveness check for Render."""
    return {"ok": True}


@app.get("/auth/login")
def auth_login() -> RedirectResponse:
    """Send the user to GitHub to sign in."""
    return RedirectResponse(login_url())


@app.get("/auth/callback")
def auth_callback(code: str, state: str) -> RedirectResponse:
    """GitHub sends the user back here; we issue our own session token."""
    token = exchange_code(code, state)
    login = GitHubClient(token).get_user()["login"]
    role = save_user(login, token)
    db.audit(None, login, "signed_in", {"role": role})
    return RedirectResponse(f"{get_settings().frontend_url}/#token={create_jwt(login, role)}")


@app.get("/me")
def me(user: dict = Depends(current_user)) -> dict:
    """Who is signed in."""
    return {"login": user["sub"], "role": user["role"]}


@app.get("/candidates")
def candidates(user: dict = Depends(current_user)) -> list[dict]:
    """Most recently found open candidate issues first."""
    return db.fetch_all("SELECT * FROM candidates WHERE status = 'new' ORDER BY created_at DESC, score DESC LIMIT 50")


@app.post("/scout/run", status_code=202)
def scout_run(user: dict = Depends(require_owner)) -> dict:
    """Queue a Scout run."""
    enqueue("scout", {})
    return {"queued": True}


@app.post("/candidates/{candidate_id}/start", status_code=202)
def start(candidate_id: int, user: dict = Depends(require_owner)) -> dict:
    """Start working on a candidate issue (this click is the human's go-ahead)."""
    try:
        contribution_id = workflow.create_contribution(candidate_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    db.audit(contribution_id, user["sub"], "started", {"candidate_id": candidate_id})
    return {"contribution_id": contribution_id}


@app.get("/contributions")
def contributions(user: dict = Depends(current_user)) -> list[dict]:
    """All contributions, newest first."""
    return db.fetch_all("SELECT * FROM contributions ORDER BY id DESC")


@app.get("/contributions/{contribution_id}")
def contribution_detail(contribution_id: int, user: dict = Depends(current_user)) -> dict:
    """Everything the UI needs for one contribution: row, gate, state, history and cost."""
    row = db.fetch_one("SELECT * FROM contributions WHERE id = %s", (contribution_id,))
    if row is None:
        raise HTTPException(404, "Not found")
    values = workflow.graph_values(contribution_id)
    return {
        "contribution": row,
        "waiting": workflow.pending_interrupt(contribution_id),
        "state": {field: values.get(field) for field in UI_STATE_FIELDS},
        "audit": db.fetch_all(
            "SELECT * FROM audit_log WHERE contribution_id = %s ORDER BY id DESC LIMIT 50", (contribution_id,)
        ),
        "llm": db.fetch_one(
            """SELECT count(*) AS calls, coalesce(sum(input_tokens), 0) AS input_tokens,
               coalesce(sum(output_tokens), 0) AS output_tokens, coalesce(sum(cost_usd), 0) AS cost_usd,
               coalesce(avg(latency_ms), 0)::int AS avg_latency_ms
               FROM llm_calls WHERE contribution_id = %s""",
            (contribution_id,),
        ),
    }


@app.post("/contributions/{contribution_id}/decision", status_code=202)
def decide(contribution_id: int, decision: Decision, user: dict = Depends(require_owner)) -> dict:
    """Record a human decision at a gate and resume the workflow in the background."""
    try:
        workflow.check_decision(contribution_id, decision.action)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    waiting = workflow.pending_interrupt(contribution_id)
    enqueue(
        "resume",
        {
            "contribution_id": contribution_id,
            "expect": waiting["type"],
            "actor": user["sub"],
            "value": decision.model_dump(),
        },
    )
    return {"queued": True}


@app.post("/sandbox/result", status_code=202)
async def sandbox_result(request: Request, x_signature_256: str = Header(default="")) -> dict:
    """Signed callback from the GitHub Actions sandbox with the test result."""
    body = await request.body()
    if not signature_is_valid(body, x_signature_256):
        raise HTTPException(401, "Bad signature")
    result = SandboxResult(**json.loads(body))
    if seen_before(f"sandbox:{result.run_id}"):
        return {"duplicate": True}
    save_raw("sandbox_results", result.model_dump())
    value = {"passed": result.passed, "output": result.output[-5000:]}
    enqueue("resume", {"contribution_id": result.contribution_id, "expect": "wait_tests", "value": value})
    return {"queued": True}


@app.post("/tasks/tick", status_code=202)
def tick(x_tick_secret: str = Header(default=""), scout: bool = False) -> dict:
    """Called by a scheduled GitHub Action: poll PR reviews and drain the job queue."""
    secret = get_settings().tick_secret
    if not secret or not hmac.compare_digest(x_tick_secret, secret):
        raise HTTPException(401, "Bad tick secret")
    enqueue("poll_reviews", {})
    if scout:
        enqueue("scout", {})
    threading.Thread(target=run_pending, kwargs={"max_jobs": 50}, daemon=True).start()
    return {"queued": True}


@app.get("/metrics")
def metrics(user: dict = Depends(current_user)) -> dict:
    """Headline numbers for the dashboard."""
    return {
        "contributions": db.fetch_all(
            "SELECT status, count(*) AS n FROM contributions GROUP BY status ORDER BY status"
        ),
        "llm_by_agent": db.fetch_all(
            """SELECT agent, count(*) AS calls, sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
               round(sum(cost_usd)::numeric, 4) AS cost_usd, avg(latency_ms)::int AS avg_latency_ms
               FROM llm_calls GROUP BY agent ORDER BY agent"""
        ),
        "jobs": db.fetch_all("SELECT status, count(*) AS n FROM jobs GROUP BY status ORDER BY status"),
    }
