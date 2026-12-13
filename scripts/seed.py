"""Seed a few vehicles so the dashboard has something to show.

Everything goes through the same staged-then-confirmed path as the app, so the
seed doubles as a check that the intake flow works.
"""

import argparse
import sys
import pathlib
from datetime import date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.db import SessionLocal, create_all  # noqa: E402
from app.intake import confirm_draft, create_draft  # noqa: E402
from app.models import Vehicle  # noqa: E402


def days(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


SAMPLES = [
    {
        "owner": {"phone": "9876543210", "name": "Ravi Kumar", "language": "hi"},
        "vehicle": {"reg_number": "MH12AB1234", "vehicle_class": "two_wheeler", "make": "Honda", "model": "Activa 6G"},
        "documents": [
            {"doc_type": "insurance", "identifier": "POL-4471209", "issuer": "ICICI Lombard", "valid_until": days(12)},
            {"doc_type": "puc", "identifier": "PUC-MH12-88213", "issuer": "MH RTO centre", "valid_until": days(140)},
            {"doc_type": "licence", "identifier": "MH1220110012345", "valid_until": days(900)},
        ],
    },
    {
        "owner": {"phone": "9812345678", "name": "Sunita Devi", "language": "hi"},
        "vehicle": {"reg_number": "DL8CAF5030", "vehicle_class": "car", "make": "Maruti", "model": "Swift"},
        "documents": [
            {"doc_type": "insurance", "identifier": "POL-9982113", "issuer": "HDFC Ergo", "valid_until": days(-9)},
            {"doc_type": "puc", "identifier": "PUC-DL8-11004", "valid_until": days(21)},
        ],
    },
    {
        "owner": {"phone": "9765432109", "name": "Imran Sheikh", "language": "en"},
        "vehicle": {"reg_number": "KA05MJ7788", "vehicle_class": "two_wheeler", "make": "TVS", "model": "Jupiter"},
        "documents": [
            {"doc_type": "insurance", "identifier": "POL-5521004", "issuer": "Bajaj Allianz", "valid_until": days(300)},
            {"doc_type": "puc", "identifier": "PUC-KA05-77120", "valid_until": days(260)},
        ],
    },
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--if-empty", action="store_true", help="skip seeding when vehicles already exist")
    args = parser.parse_args()

    create_all()
    with SessionLocal() as session:
        existing = session.execute(select(func.count()).select_from(Vehicle)).scalar_one()
        if existing and args.if_empty:
            print(f"{existing} vehicles already there, nothing seeded")
            return 0

        for sample in SAMPLES:
            draft = create_draft(
                session,
                channel="manual",
                phone=sample["owner"]["phone"],
                payload=sample,
                actor="seed",
            )
            report = confirm_draft(session, draft.id, actor="seed")
            print(f"seeded {report['reg_number']}: {report['overall_status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
