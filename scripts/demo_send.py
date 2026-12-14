"""Seed synthetic owners and run the send path end to end.

    WEBHOOK_SECRET=dev-secret NTFY_TOPIC=gaadi-sathi-demo-7f3c \
        python3 scripts/demo_send.py

Every owner, plate and policy number here is invented. Nothing is sent to a
real number: the demo channel is a free ntfy.sh topic, so the message lands
somewhere you can open and read.
"""

import hashlib
import hmac
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
SECRET = os.environ.get("WEBHOOK_SECRET", "")


def call(path: str, body: dict | None = None):
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode() if body is not None else b""
    headers = {"Content-Type": "application/json"}
    if body is not None:
        timestamp = int(time.time())
        headers["X-Gaadi-Timestamp"] = str(timestamp)
        headers["X-Gaadi-Signature"] = "sha256=" + hmac.new(
            SECRET.encode(), str(timestamp).encode() + b"." + raw, hashlib.sha256
        ).hexdigest()
    request = urllib.request.Request(BASE_URL + path, data=raw if body is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def day(offset: int) -> str:
    return str(date.today() + timedelta(days=offset))


def event(event_id: str, reg: str, phone: str, name: str, language: str, insurance: int, puc: int, licence: int | None):
    documents = [
        {"doc_type": "insurance", "identifier": f"POL-{reg}", "valid_until": day(insurance)},
        {"doc_type": "puc", "identifier": f"PUC-{reg}", "valid_until": day(puc)},
    ]
    if licence is not None:
        documents.append({"doc_type": "licence", "identifier": f"DL-{reg}", "valid_until": day(licence)})
    return {
        "event_id": event_id,
        "event": "intake.confirmed",
        "source": "whatsapp",
        "data": {
            "owner": {"phone": phone, "name": name, "language": language},
            "vehicle": {"reg_number": reg, "vehicle_class": "two_wheeler", "make": "Honda", "model": "Activa"},
            "documents": documents,
            "consent": {"reminders": True, "evidence": "owner said haan, reminder bhejna", "language": language},
        },
    }


def main() -> int:
    if not SECRET:
        print("WEBHOOK_SECRET is not set", file=sys.stderr)
        return 2

    run = str(int(time.time()))
    seed = [
        ("GJ01XY9876", "9000000001", "Meera Joshi", "hi", 12, 400, 20),
        ("RJ14CV0002", "9000000002", "Imran Sheikh", "en", 5, 200, None),
        ("TN09BQ4455", "9000000003", "Lakshmi Iyer", "en", 300, 300, 7),
        ("UP16AB3344", "9000000004", "Suman Verma", "hi", 25, 300, None),
    ]
    print("seeding synthetic owners through the signed webhook")
    for index, (reg, phone, name, language, insurance, puc, licence) in enumerate(seed, start=1):
        status, body = call(
            "/api/webhooks/intake",
            event(f"send-demo-{run}-{index}", reg, phone, name, language, insurance, puc, licence),
        )
        print(f"  {reg:<12} {name:<14} HTTP {status}  {body.get('status')}  {body.get('overall_status')}")

    opt_out = {
        "event_id": f"send-demo-{run}-optout",
        "event": "consent.recorded",
        "source": "whatsapp",
        "data": {"phone": "9000000004", "consent": {"reminders": False, "evidence": "owner said band karo"}},
    }
    status, body = call("/api/webhooks/intake", opt_out)
    print(f"\nSuman Verma opts out before anything is due: HTTP {status} consent={body.get('consent')}")

    renewal = {
        "event_id": f"send-demo-{run}-renewal",
        "event": "document.renewed",
        "source": "whatsapp",
        "data": {
            "reg_number": "RJ14CV0002",
            "document": {"doc_type": "insurance", "identifier": "POL-RJ14CV0002-R", "valid_until": day(365)},
        },
    }
    status, body = call("/api/webhooks/intake", renewal)
    print(f"Imran Sheikh renews insurance for a year: HTTP {status} {body.get('overall_status')}")

    print("\nthe cadence as the worker sees it")
    _, stages = call("/api/reminders/stages?within_days=60")
    _, due = call("/api/reminders/due?within_days=30")
    for item in stages["items"]:
        subject = item["reg_number"] or "owner"
        print(
            f"  {item['due_on']}  {item['stage']:>2}d  {item['doc_type']:<9} {subject:<12} "
            f"{item['owner_name']:<14} {item['status']}"
        )
    print(
        f"  queued in the next 30 days: {due['count']}, of which due today: "
        f"{len([i for i in due['items'] if i['due_on'] <= str(date.today())])}, "
        f"suppressed without consent: {due['suppressed_without_consent']}"
    )


    print("\ndry run: nothing is sent, nothing is written")
    from app.worker import run_once

    preview = run_once(dry_run=True)
    for item in preview["previews"]:
        first_line = item["text"].splitlines()[0]
        print(f"  [{item['language']}] {item['to']}  {item['doc_type']:<9} {first_line}")
    print(f"  would send {len(preview['previews'])} of {preview['considered']} queued")

    if "--dry-run" in sys.argv:
        print("\nstopping before the real send (--dry-run)")
        return 0

    print(f"\nreal send through the {os.environ.get('DELIVERY_CHANNEL', 'outbox')} channel")
    result = run_once()
    print(f"  sent={result['sent']} failed={result['failed']} skipped={result['skipped']} cancelled={result['cancelled']}")

    _, attempts = call("/api/reminders/attempts")
    print("\nwhat the record kept")
    for attempt in attempts["attempts"]:
        print(
            f"  #{attempt['attempt_no']} {attempt['channel']:<8} {attempt['status']:<7} "
            f"{attempt['doc_type']:<9} {str(attempt['reg_number'] or 'owner'):<12} "
            f"{attempt['language']}  id={attempt['provider_message_id']}"
        )
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        print(f"\nread it here: https://ntfy.sh/{topic}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
