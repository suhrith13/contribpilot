import os

import fakeredis
import mongomock
import psycopg
import pytest
from cryptography.fernet import Fernet

os.environ.update(
    {
        "DATABASE_URL": os.environ.get(
            "TEST_DATABASE_URL", "postgresql://contribpilot:contribpilot@localhost:5432/contribpilot_test"
        ),
        "LLM_PROVIDER": "fake",
        "EMBEDDING_PROVIDER": "hash",
        "RERANK_ENABLED": "false",
        "SANDBOX_MODE": "fake",
        "GITHUB_OWNER_LOGIN": "owner",
        "JWT_SECRET": "test-jwt-secret-with-enough-length-1234",
        "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "SANDBOX_CALLBACK_SECRET": "sandbox-secret",
        "TICK_SECRET": "tick-secret",
        "RUN_BACKGROUND_WORKER": "false",
        "LANGSMITH_TRACING": "false",
    }
)

from app import db, stores  # noqa: E402
from app.llm import FakeLLM, set_llm  # noqa: E402
from app.rules import get_rules  # noqa: E402
from app.settings import get_settings  # noqa: E402

TABLES = ["audit_log", "llm_calls", "jobs", "code_chunks", "contributions", "candidates", "users"]
CHECKPOINT_TABLES = ["checkpoints", "checkpoint_blobs", "checkpoint_writes"]


@pytest.fixture(scope="session", autouse=True)
def database():
    """Create the schema once for the whole test run."""
    db.init_db()
    yield


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    """Empty tables and use in-memory Redis and MongoDB for every test."""
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
        for table in CHECKPOINT_TABLES:
            conn.execute(f"DO $$ BEGIN IF to_regclass('{table}') IS NOT NULL THEN TRUNCATE {table}; END IF; END $$")
    fake_redis = fakeredis.FakeRedis(decode_responses=True)
    fake_mongo = mongomock.MongoClient()["test"]
    monkeypatch.setattr(stores, "get_redis", lambda: fake_redis)
    monkeypatch.setattr(stores, "get_mongo", lambda: fake_mongo)
    for module in ("app.github", "app.auth", "app.scout"):
        monkeypatch.setattr(f"{module}.get_redis", lambda: fake_redis, raising=False)
    set_llm(FakeLLM())
    get_rules.cache_clear()
    yield fake_redis


@pytest.fixture
def fake_llm():
    """A FakeLLM the test can load with answers."""
    llm = FakeLLM()
    set_llm(llm)
    return llm
