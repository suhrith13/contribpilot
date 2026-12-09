import logging
import traceback
from collections.abc import Callable

from psycopg.types.json import Jsonb

from app import db

MAX_ATTEMPTS = 3
log = logging.getLogger("jobs")
HANDLERS: dict[str, Callable[[dict], None]] = {}


class RetryLater(Exception):
    """Raised by a handler that cannot run right now (for example, a lock is busy)."""


def handler(kind: str):
    """Decorator that registers a function as the handler for one job kind."""

    def register(function: Callable[[dict], None]) -> Callable[[dict], None]:
        HANDLERS[kind] = function
        return function

    return register


def enqueue(kind: str, payload: dict, delay_seconds: int = 0) -> None:
    """Add a job to the Postgres queue."""
    db.execute(
        "INSERT INTO jobs (kind, payload, run_after) VALUES (%s, %s, now() + make_interval(secs => %s))",
        (kind, Jsonb(payload), delay_seconds),
    )


def claim_next() -> dict | None:
    """Take the oldest ready job, or one whose worker died; SKIP LOCKED means two workers never take the same one."""
    return db.fetch_one(
        """UPDATE jobs SET status = 'running', attempts = attempts + 1, updated_at = now()
           WHERE id = (
               SELECT id FROM jobs
               WHERE (status = 'pending' AND run_after <= now())
                  OR (status = 'running' AND updated_at < now() - interval '15 minutes')
               ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1
           )
           RETURNING *"""
    )


def mark_done(job_id: int) -> None:
    """Mark a job finished."""
    db.execute("UPDATE jobs SET status = 'done', updated_at = now() WHERE id = %s", (job_id,))


def postpone(job_id: int, seconds: int) -> None:
    """Put a job back in the queue without counting it as a failure."""
    db.execute(
        """UPDATE jobs SET status = 'pending', attempts = attempts - 1,
           run_after = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s""",
        (seconds, job_id),
    )


def mark_failed(job: dict, error: str) -> None:
    """Retry with exponential backoff, or give up after MAX_ATTEMPTS."""
    if job["attempts"] < MAX_ATTEMPTS:
        db.execute(
            """UPDATE jobs SET status = 'pending', last_error = %s,
               run_after = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s""",
            (error[-2000:], 30 * 2 ** job["attempts"], job["id"]),
        )
    else:
        db.execute(
            "UPDATE jobs SET status = 'failed', last_error = %s, updated_at = now() WHERE id = %s",
            (error[-2000:], job["id"]),
        )


def run_one() -> bool:
    """Run a single job if one is ready. Returns True if a job was taken."""
    job = claim_next()
    if job is None:
        return False
    try:
        HANDLERS[job["kind"]](job["payload"])
        mark_done(job["id"])
    except RetryLater:
        postpone(job["id"], 15)
    except Exception:
        log.exception("job %s (%s) failed", job["id"], job["kind"])
        mark_failed(job, traceback.format_exc())
    return True


def run_pending(max_jobs: int = 20) -> int:
    """Run ready jobs until the queue is empty or max_jobs is reached."""
    count = 0
    while count < max_jobs and run_one():
        count += 1
    return count
