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


def _write_env(path: pathlib.Path, database_url: str) -> None:
    """Set DATABASE_URL and leave every other line alone.

    Rewriting the whole file used to drop WEBHOOK_SECRET and the delivery
    settings the moment someone re-ran this script.
    """
    kept = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("DATABASE_URL=") or not line.strip():
                continue
            kept.append(line)
    path.write_text("\n".join([f"DATABASE_URL={database_url}", *kept]) + "\n", encoding="utf-8")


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

    _write_env(ROOT / ".env", dev_url)

    print()
    print("dev  :", dev_url)
    print("test :", test_url)
    print()
    print("wrote .env with DATABASE_URL")
    return 0


if __name__ == "__main__":
    sys.exit(main())
