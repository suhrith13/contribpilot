from app import db, jobs


def test_jobs_run_in_order_and_finish():
    seen = []
    jobs.HANDLERS["test_kind"] = lambda payload: seen.append(payload["n"])
    jobs.enqueue("test_kind", {"n": 1})
    jobs.enqueue("test_kind", {"n": 2})
    assert jobs.run_pending() == 2
    assert seen == [1, 2]
    assert db.fetch_one("SELECT count(*) AS n FROM jobs WHERE status = 'done'")["n"] == 2


def test_failed_job_is_retried_later_then_marked_failed():
    def explode(payload):
        raise RuntimeError("boom")

    jobs.HANDLERS["explode"] = explode
    jobs.enqueue("explode", {})
    jobs.run_one()
    job = db.fetch_one("SELECT * FROM jobs")
    assert job["status"] == "pending" and job["attempts"] == 1 and "boom" in job["last_error"]
    for _ in range(jobs.MAX_ATTEMPTS - 1):
        db.execute("UPDATE jobs SET run_after = now()")
        jobs.run_one()
    assert db.fetch_one("SELECT status FROM jobs")["status"] == "failed"


def test_retry_later_does_not_count_as_failure():
    def busy(payload):
        raise jobs.RetryLater()

    jobs.HANDLERS["busy"] = busy
    jobs.enqueue("busy", {})
    jobs.run_one()
    job = db.fetch_one("SELECT * FROM jobs")
    assert job["status"] == "pending" and job["attempts"] == 0


def test_delayed_job_waits():
    jobs.HANDLERS["later"] = lambda payload: None
    jobs.enqueue("later", {}, delay_seconds=3600)
    assert jobs.run_one() is False
