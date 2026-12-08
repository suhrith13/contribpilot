import json

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from app import db, jobs, workflow
from app.auth import create_jwt
from app.main import app
from app.sandbox import sign
from tests.test_graph import GOOD_CODE, PLAN, FakeTools

OWNER = {"Authorization": f"Bearer {create_jwt('owner', 'owner')}"}
VIEWER = {"Authorization": f"Bearer {create_jwt('viewer', 'viewer')}"}


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def memory_workflow(monkeypatch):
    """Run workflows with an in-memory checkpointer and fake tools."""
    fake = FakeTools()
    monkeypatch.setattr("app.graph.call_tool", fake)
    monkeypatch.setattr("app.agents.analyst.call_tool", fake)
    workflow.use_checkpointer(InMemorySaver())
    yield fake
    workflow.use_checkpointer(None)


def add_candidate(number: int = 7) -> int:
    row = db.fetch_one(
        """INSERT INTO candidates (repo, issue_number, title, url, body, score)
           VALUES ('up/repo', %s, 'Slugs', 'u', 'body', 0.8) RETURNING id""",
        (number,),
    )
    return row["id"]


def test_health_needs_no_login(client):
    assert client.get("/health").json() == {"ok": True}


def test_protected_routes_need_login_and_owner_role(client):
    assert client.get("/candidates").status_code == 401
    assert client.get("/candidates", headers=VIEWER).status_code == 200
    assert client.post("/scout/run", headers=VIEWER).status_code == 403
    assert client.post("/scout/run", headers=OWNER).status_code == 202


def test_full_start_and_decision_flow(client, memory_workflow, fake_llm):
    fake_llm.answers = {"planner": [PLAN], "coder": [GOOD_CODE]}
    candidate_id = add_candidate()
    contribution_id = client.post(f"/candidates/{candidate_id}/start", headers=OWNER).json()["contribution_id"]
    jobs.run_pending()
    detail = client.get(f"/contributions/{contribution_id}", headers=VIEWER).json()
    assert detail["waiting"]["type"] == "approve_plan"
    assert detail["contribution"]["waiting_for"] == "approve_plan"
    assert detail["llm"]["calls"] == 1
    assert (
        client.post(
            f"/contributions/{contribution_id}/decision", headers=OWNER, json={"action": "merge-it"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/contributions/{contribution_id}/decision", headers=VIEWER, json={"action": "approve"}
        ).status_code
        == 403
    )
    assert (
        client.post(f"/contributions/{contribution_id}/decision", headers=OWNER, json={"action": "approve"}).status_code
        == 202
    )
    jobs.run_pending()
    assert workflow.pending_interrupt(contribution_id)["type"] == "wait_tests"
    assert (
        client.post(f"/contributions/{contribution_id}/decision", headers=OWNER, json={"action": "approve"}).status_code
        == 409
    )


def test_sandbox_callback_is_signed_and_deduplicated(client, memory_workflow, fake_llm):
    fake_llm.answers = {
        "planner": [PLAN],
        "coder": [GOOD_CODE],
        "reviewer": [{"approved": True, "pr_title": "t", "pr_body": "b"}],
    }
    contribution_id = workflow.create_contribution(add_candidate())
    jobs.run_pending()
    workflow.handle_resume({"contribution_id": contribution_id, "value": {"action": "approve"}})
    body = json.dumps(
        {"contribution_id": contribution_id, "run_id": "99-1", "passed": True, "output": "3 passed"}
    ).encode()
    assert client.post("/sandbox/result", content=body, headers={"X-Signature-256": "sha256=wrong"}).status_code == 401
    assert client.post("/sandbox/result", content=body, headers={"X-Signature-256": sign(body)}).json() == {
        "queued": True
    }
    assert client.post("/sandbox/result", content=body, headers={"X-Signature-256": sign(body)}).json() == {
        "duplicate": True
    }
    jobs.run_pending()
    assert workflow.pending_interrupt(contribution_id)["type"] == "approve_pr"


def test_stale_resume_is_ignored(memory_workflow, fake_llm):
    fake_llm.answers = {"planner": [PLAN]}
    contribution_id = workflow.create_contribution(add_candidate())
    jobs.run_pending()
    workflow.handle_resume({"contribution_id": contribution_id, "expect": "wait_tests", "value": {"passed": True}})
    assert workflow.pending_interrupt(contribution_id)["type"] == "approve_plan"


def test_open_pr_limit_is_enforced(memory_workflow):
    for number in (1, 2):
        db.execute(
            "INSERT INTO contributions (repo, issue_number, pr_number, status) VALUES ('a/b', %s, %s, 'waiting')",
            (number, number),
        )
    with pytest.raises(ValueError, match="Open PR limit"):
        workflow.create_contribution(add_candidate())


def test_tick_requires_secret(client):
    assert client.post("/tasks/tick").status_code == 401
    assert client.post("/tasks/tick", headers={"X-Tick-Secret": "tick-secret"}).status_code == 202


def test_metrics_report_llm_usage(client, memory_workflow, fake_llm):
    fake_llm.answers = {"planner": [PLAN]}
    workflow.create_contribution(add_candidate())
    jobs.run_pending()
    data = client.get("/metrics", headers=VIEWER).json()
    assert data["llm_by_agent"][0]["agent"] == "planner"
