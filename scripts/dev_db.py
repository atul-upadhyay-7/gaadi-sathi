"""Start a local Postgres for development.

No Docker and no hosted service: pgserver ships a real Postgres server, runs it
against ./.pgdata and keeps it up for the life of the checkout. The app only
reads DATABASE_URL, so pointing it at Neon, Supabase or Render later is a
one-line change with no code difference.
"""

import pathlib
import sys

import pgserver

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / ".pgdata"
DATABASES = ("gaadi_sathi", "gaadi_sathi_test")


def main() -> int:
    DATA_DIR.mkdir(exist_ok=True)
    server = pgserver.get_server(str(DATA_DIR), cleanup_mode=None)

    for name in DATABASES:
        try:
            server.psql(f"CREATE DATABASE {name}")
            print(f"created database {name}")
        except Exception:
            print(f"database {name} already there")

    base = server.get_uri()  # postgresql://postgres:@/postgres?host=/path/to/socket
    driver = base.replace("postgresql://", "postgresql+psycopg2://", 1)
    dev_url = driver.replace("/postgres?", "/gaadi_sathi?", 1)
    test_url = driver.replace("/postgres?", "/gaadi_sathi_test?", 1)

    (ROOT / ".env").write_text(f"DATABASE_URL={dev_url}\n", encoding="utf-8")

    print()
    print("dev  :", dev_url)
    print("test :", test_url)
    print()
    print("wrote .env with DATABASE_URL")
    return 0


if __name__ == "__main__":
    sys.exit(main())
