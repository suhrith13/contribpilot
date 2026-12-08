from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.settings import get_settings

SCHEMA_FILE = Path(__file__).parent / "schema.sql"


def connect() -> psycopg.Connection:
    """Open a Postgres connection that returns rows as dicts and understands vectors."""
    conn = psycopg.connect(get_settings().database_url, row_factory=dict_row, autocommit=True)
    register_vector(conn)
    return conn


def init_db() -> None:
    """Create extensions and tables if they do not exist yet."""
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        conn.execute(SCHEMA_FILE.read_text())


def fetch_all(sql: str, params: tuple | dict = ()) -> list[dict]:
    """Run a query and return every row."""
    with connect() as conn:
        return conn.execute(sql, params).fetchall()


def fetch_one(sql: str, params: tuple | dict = ()) -> dict | None:
    """Run a query and return the first row, or None."""
    with connect() as conn:
        return conn.execute(sql, params).fetchone()


def execute(sql: str, params: tuple | dict = ()) -> None:
    """Run a statement that returns nothing."""
    with connect() as conn:
        conn.execute(sql, params)


def audit(contribution_id: int | None, actor: str, action: str, detail: dict | None = None) -> None:
    """Record who did what, so every agent step can be traced later."""
    execute(
        "INSERT INTO audit_log (contribution_id, actor, action, detail) VALUES (%s, %s, %s, %s)",
        (contribution_id, actor, action, Jsonb(detail or {})),
    )
