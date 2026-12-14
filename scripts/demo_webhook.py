"""Send synthetic, signed intake events at a running server.

Every record here is invented: three fictional owners with placeholder plates.
Nothing is sent to a real number; this only exercises the webhook boundary.

    ./scripts/run_local.sh                     # in one terminal
    WEBHOOK_SECRET=dev-secret python3 scripts/demo_webhook.py
"""

import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
SECRET = os.environ.get("WEBHOOK_SECRET", "")


def call(path: str, body: dict | None = None, *, secret: str | None = None, skew: int = 0):
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode() if body is not None else b""
    headers = {"Content-Type": "application/json"}
    if body is not None:
        timestamp = int(time.time()) + skew
        signature = "sha256=" + hmac.new(
            (SECRET if secret is None else secret).encode(),
            str(timestamp).encode() + b"." + raw,
            hashlib.sha256,
        ).hexdigest()
        headers["X-Gaadi-Timestamp"] = str(timestamp)
        headers["X-Gaadi-Signature"] = signature

    request = urllib.request.Request(BASE_URL + path, data=raw if body is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def day(offset: int) -> str:
    return str(date.today() + timedelta(days=offset))


def intake(event_id: str, reg: str, phone: str, name: str, insurance: int, puc: int, consent: bool = True) -> dict:
    return {
        "event_id": event_id,
        "event": "intake.confirmed",
        "source": "whatsapp",
        "occurred_at": "2026-12-14T09:00:00+05:30",
        "data": {
            "owner": {"phone": phone, "name": name, "language": "hi"},
            "vehicle": {"reg_number": reg, "vehicle_class": "two_wheeler", "make": "Honda", "model": "Activa"},
            "documents": [
                {"doc_type": "insurance", "identifier": f"POL-{reg}", "issuer": "Synthetic General", "valid_until": day(insurance)},
                {"doc_type": "puc", "identifier": f"PUC-{reg}", "valid_until": day(puc)},
            ],
            "consent": {
                "reminders": consent,
                "evidence": "owner said haan, reminder bhejna",
                "language": "hi",
            },
        },
    }


def show(label: str, status: int, body: dict) -> None:
    keys = ("status", "duplicate", "reg_number", "overall_status", "consent", "error", "errors")
    summary = {k: body.get(k) for k in keys if k in body}
    print(f"{label:<52} HTTP {status}  {json.dumps(summary, ensure_ascii=False)}")


def main() -> int:
    if not SECRET:
        print("WEBHOOK_SECRET is not set: the server refuses every event without it", file=sys.stderr)
        return 2

    # Event ids carry the run time, so a second run is a new set of events
    # rather than a replay of the first one.
    run = str(int(time.time()))
    print(f"base url: {BASE_URL}\nrun: {run}\n")

    create = intake(f"demo-{run}-1", "GJ01XY9876", "9000000001", "Meera Joshi", insurance=20, puc=400)
    show("1. create, insurance due in 20 days", *call("/api/webhooks/intake", create))
    show("2. the same event delivered again", *call("/api/webhooks/intake", create))

    update = intake(f"demo-{run}-2", "GJ01XY9876", "9000000001", "Meera Joshi", insurance=400, puc=400)
    show("3. update, insurance renewed for a year", *call("/api/webhooks/intake", update))

    reused = intake(f"demo-{run}-2", "GJ01XY9876", "9000000001", "Meera Joshi", insurance=30, puc=400)
    show("4. same event id, different body", *call("/api/webhooks/intake", reused))

    renewal = {
        "event_id": f"demo-{run}-3",
        "event": "document.renewed",
        "source": "whatsapp",
        "data": {"reg_number": "RJ14CV0002", "document": {"doc_type": "insurance", "valid_until": day(365)}},
    }
    show("5. renewal for a vehicle not on record", *call("/api/webhooks/intake", renewal))

    show(
        "6. create RJ14CV0002",
        *call("/api/webhooks/intake", intake(f"demo-{run}-4", "RJ14CV0002", "9000000002", "Imran Sheikh", 15, 200)),
    )

    opt_out = {
        "event_id": f"demo-{run}-5",
        "event": "consent.recorded",
        "source": "whatsapp",
        "data": {"phone": "9000000002", "consent": {"reminders": False, "evidence": "owner said band karo"}},
    }
    show("7. RJ14CV0002 opts out of reminders", *call("/api/webhooks/intake", opt_out))

    show(
        "8. create TN09BQ4455, insurance due in 10 days",
        *call("/api/webhooks/intake", intake(f"demo-{run}-6", "TN09BQ4455", "9000000003", "Lakshmi Iyer", 10, 300)),
    )
    show(
        "9. signed with the wrong secret",
        *call("/api/webhooks/intake", intake(f"demo-{run}-7", "MH14ZZ0007", "9000000004", "Synthetic", 100, 100), secret="wrong-secret"),
    )
    show(
        "10. signed an hour ago (replay)",
        *call("/api/webhooks/intake", intake(f"demo-{run}-8", "MH14ZZ0007", "9000000004", "Synthetic", 100, 100), skew=-3600),
    )

    print()
    _, vehicles = call("/api/vehicles")
    print(f"vehicles on record: {vehicles.get('count')}  status counts: {vehicles.get('status_counts')}")
    _, due = call("/api/reminders/due?within_days=30")
    print(f"reminders due in 30 days: {due.get('count')}  suppressed without consent: {due.get('suppressed_without_consent')}")
    for item in due.get("items", []):
        print(f"  {item['reg_number']:<12} {item['doc_type']:<9} due {item['due_on']}  consent={item['consent']}")
    _, all_due = call("/api/reminders/due?within_days=30&consented_only=false")
    print(f"including owners who opted out: {all_due.get('count')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
