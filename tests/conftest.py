"""Test fixtures. Tests run against a real Postgres, not SQLite, so the
constraints the app relies on (partial unique indexes, JSONB) are exercised."""

import os
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        return url
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip().replace("/gaadi_sathi?", "/gaadi_sathi_test?")
    raise RuntimeError("no test database: set TEST_DATABASE_URL or run scripts/dev_db.py first")


# Must happen before the app package is imported: app.db builds the engine at import.
os.environ["DATABASE_URL"] = _database_url()
# The webhook is closed without a secret; tests sign with this one.
os.environ.setdefault("WEBHOOK_SECRET", "test-secret")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

TABLES = (
    "owners, vehicles, compliance_documents, intake_drafts, audit_events, reminders, "
    "consents, webhook_events, delivery_attempts"
)


@pytest.fixture(scope="session", autouse=True)
def schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def clean_tables():
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def client():
    return TestClient(app)
