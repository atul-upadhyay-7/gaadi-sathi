"""Create the tables. Safe to run repeatedly."""

import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.db import create_all  # noqa: E402

if __name__ == "__main__":
    create_all()
    print("tables created")
