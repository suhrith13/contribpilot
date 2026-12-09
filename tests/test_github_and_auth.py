import time

import httpx
import pytest
from fastapi import HTTPException

from app import auth
from app.github import GitHubClient, GitHubError, RateLimited


def client_with(handler) -> GitHubClient:
    """GitHubClient whose HTTP calls go to a fake handler instead of the internet."""
    http = httpx.Client(base_url="https://api.github.test", transport=httpx.MockTransport(handler))
    return GitHubClient(http=http)


def test_retries_server_errors_then_succeeds(monkeypatch):
    monkeypatch.setattr("tenacity.nap.time.sleep", lambda seconds: None)
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(502)
        return httpx.Response(200, json={"login": "owner"}, headers={"x-ratelimit-remaining": "4999"})

    assert client_with(handler).get_user()["login"] == "owner"
    assert len(calls) == 3


def test_client_errors_are_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(422, json={"message": "bad"})

    with pytest.raises(GitHubError) as error:
        client_with(handler).get_user()
    assert error.value.status == 422 and len(calls) == 1


def test_missing_file_returns_none():
    assert client_with(lambda request: httpx.Response(404)).get_file("a/b", "nope.md") is None


def test_stops_when_rate_budget_is_low(clean_state):
    clean_state.set("github:rate_remaining", "5")
    clean_state.set("github:rate_reset", str(time.time() + 600))
    with pytest.raises(RateLimited):
        client_with(lambda request: httpx.Response(200, json={})).get_user()


def test_jwt_round_trip_and_tampering():
    token = auth.create_jwt("owner", "owner")
    assert auth.decode_jwt(token)["role"] == "owner"
    with pytest.raises(HTTPException):
        auth.decode_jwt(token + "x")


def test_only_owner_token_is_stored_and_it_is_encrypted():
    assert auth.save_user("owner", "gho_secret_owner_token") == "owner"
    assert auth.save_user("someone", "gho_viewer_token") == "viewer"
    from app import db

    rows = {row["github_login"]: row for row in db.fetch_all("SELECT * FROM users")}
    assert rows["someone"]["access_token_encrypted"] is None
    assert "gho_secret" not in rows["owner"]["access_token_encrypted"]
    assert auth.owner_token() == "gho_secret_owner_token"


def test_oauth_state_must_match():
    with pytest.raises(HTTPException):
        auth.exchange_code("code", "made-up-state")


def test_oauth_exchange_with_valid_state():
    url = auth.login_url()
    state = url.split("state=")[1]
    http = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"access_token": "gho_abc"}))
    )
    assert auth.exchange_code("code", state, http=http) == "gho_abc"
    with pytest.raises(HTTPException):
        auth.exchange_code("code", state, http=http)


def test_weak_jwt_secret_is_refused(monkeypatch):
    monkeypatch.setattr(auth.get_settings(), "jwt_secret", "")
    with pytest.raises(RuntimeError):
        auth.create_jwt("owner", "owner")


def test_empty_sandbox_secret_accepts_nothing(monkeypatch):
    from app import sandbox

    monkeypatch.setattr(sandbox.get_settings(), "sandbox_callback_secret", "")
    assert sandbox.signature_is_valid(b"{}", sandbox.sign(b"{}")) is False


def test_search_limit_does_not_affect_core_budget(clean_state):
    headers = {
        "x-ratelimit-resource": "search",
        "x-ratelimit-remaining": "29",
        "x-ratelimit-reset": str(time.time() + 60),
    }
    client = client_with(lambda request: httpx.Response(200, json={"items": []}, headers=headers))
    client.search_issues("label:bug")
    assert clean_state.get("github:rate_remaining") is None
