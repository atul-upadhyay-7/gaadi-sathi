#!/usr/bin/env bash
# Start the local database, create tables, seed samples and run the app.
set -euo pipefail
cd "$(dirname "$0")/.."

python3 scripts/dev_db.py
# creates missing tables and adds the columns an existing database needs
python3 scripts/migrate.py
python3 scripts/seed.py --if-empty

exec python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
