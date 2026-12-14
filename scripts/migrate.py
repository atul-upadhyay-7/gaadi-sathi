"""Bring an existing database up to the current model.

Stopgap until Alembic: create_all() adds tables that are missing, but it will
not add a column to a table that already exists. The statements below do that,
and every one is idempotent, so running this twice is safe.

    python3 scripts/migrate.py
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.db import create_all, engine  # noqa: E402

STATEMENTS = (
    "ALTER TABLE reminders ADD COLUMN IF NOT EXISTS stage integer NOT NULL DEFAULT 30",
    "CREATE INDEX IF NOT EXISTS ix_reminders_document_stage ON reminders (document_id, stage)",
)


def main() -> int:
    create_all()
    print("tables created or already there")
    with engine.begin() as conn:
        for statement in STATEMENTS:
            conn.execute(text(statement))
            print("applied:", statement)
    print("database is at the current model")
    return 0


if __name__ == "__main__":
    sys.exit(main())
