"""The verified webhook boundary: signature, replay, idempotency, consent."""

import hashlib
import hmac
import json
import time
from datetime import date, timedelta

from sqlalchemy import text

from app.config import get_settings
from app.db import engine

SECRET = "test-secret"
URL = "/api/webhooks/intake"


def signed(body: dict, *, secret: str = SECRET, timestamp: int | None = None) -> tuple[bytes, dict]:
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    ts = int(time.time()) if timestamp is None else timestamp
    signature = "sha256=" + hmac.new(secret.encode(), str(ts).encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, {
        "Content-Type": "application/json",
        "X-Gaadi-Timestamp": str(ts),
        "X-Gaadi-Signature": signature,
    }


def post(client, body: dict, **kwargs):
    raw, headers = signed(body, **kwargs)
    return client.post(URL, content=raw, headers=headers)


def intake_event(
    event_id: str = "evt-create-1",
    reg: str = "GJ01XY9876",
    phone: str = "9000000001",
    insurance_days: int = 200,
    puc_days: int = 200,
    consent: bool | None = True,
    source: str = "whatsapp",
) -> dict:
    data = {
        "owner": {"phone": phone, "name": "Meera Joshi", "language": "hi"},
        "vehicle": {"reg_number": reg, "vehicle_class": "two_wheeler", "make": "Hero", "model": "Splendor"},
        "documents": [
            {
                "doc_type": "insurance",
                "identifier": "POL-778812",
                "valid_until": str(date.today() + timedelta(days=insurance_days)),
            },
            {"doc_type": "puc", "valid_until": str(date.today() + timedelta(days=puc_days))},
        ],
    }
    if consent is not None:
        data["consent"] = {"reminders": consent, "evidence": "owner said haan, reminder bhejo", "language": "hi"}
    return {"event_id": event_id, "event": "intake.confirmed", "source": source, "data": data}


def counts() -> tuple[int, int, int]:
    with engine.begin() as conn:
        vehicles = conn.execute(text("SELECT count(*) FROM vehicles")).scalar_one()
        documents = conn.execute(text("SELECT count(*) FROM compliance_documents")).scalar_one()
        events = conn.execute(text("SELECT count(*) FROM webhook_events")).scalar_one()
    return vehicles, documents, events


def test_missing_signature_is_refused(client):
    response = client.post(URL, json=intake_event())
    assert response.status_code == 401
    assert counts() == (0, 0, 0)


def test_wrong_secret_is_refused(client):
    response = post(client, intake_event(), secret="not-the-secret")
    assert response.status_code == 401
    assert counts() == (0, 0, 0)


def test_stale_timestamp_is_refused(client):
    response = post(client, intake_event(), timestamp=int(time.time()) - 3600)
    assert response.status_code == 409
    assert counts() == (0, 0, 0)


def test_webhook_is_closed_when_no_secret_is_configured(client):
    settings = get_settings()
    original = settings.webhook_secret
    settings.webhook_secret = ""
    try:
        response = post(client, intake_event())
        assert response.status_code == 503
        assert counts() == (0, 0, 0)
    finally:
        settings.webhook_secret = original


def test_confirmed_event_writes_the_record_and_the_consent(client):
    response = post(client, intake_event(insurance_days=20, puc_days=400))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "processed"
    assert body["duplicate"] is False
    assert body["reg_number"] == "GJ01XY9876"
    assert body["overall_status"] == "due_soon"
    assert body["consent"] == "granted"

    vehicle = client.get("/api/vehicles/GJ01XY9876").json()
    assert {d["doc_type"] for d in vehicle["documents"]} == {"insurance", "puc"}

    with engine.begin() as conn:
        source = conn.execute(text("SELECT source FROM compliance_documents LIMIT 1")).scalar_one()
        confirmed = conn.execute(
            text("SELECT count(*) FROM compliance_documents WHERE confirmed_at IS NOT NULL")
        ).scalar_one()
        consent = conn.execute(text("SELECT status, channel, evidence FROM consents")).one()
        actions = [r[0] for r in conn.execute(text("SELECT action FROM audit_events"))]
    assert source == "whatsapp"
    assert confirmed == 2
    assert consent[0] == "granted"
    assert consent[1] == "whatsapp"
    assert "haan" in consent[2]
    assert "consent.granted" in actions
    assert "intake.confirmed" in actions

    due = client.get("/api/reminders/due?within_days=30").json()
    assert due["count"] == 3  # the whole cadence for a document expiring in 20 days
    assert {item["stage"] for item in due["items"]} == {30, 7, 1}
    assert due["items"][0]["consent"] == "granted"


def test_duplicate_delivery_writes_nothing_twice(client):
    event = intake_event()
    first = post(client, event)
    second = post(client, event)
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["vehicle_id"] == first.json()["vehicle_id"]

    vehicles, documents, events = counts()
    assert (vehicles, documents, events) == (1, 2, 1)
    with engine.begin() as conn:
        duplicates = conn.execute(text("SELECT duplicates FROM webhook_events")).scalar_one()
    assert duplicates == 1


def test_update_event_replaces_the_active_expiry(client):
    assert post(client, intake_event(insurance_days=20)).status_code == 200
    updated = post(client, intake_event(event_id="evt-update-1", insurance_days=400))
    assert updated.status_code == 200, updated.text
    assert updated.json()["overall_status"] == "ok"

    with engine.begin() as conn:
        active = conn.execute(
            text("SELECT count(*) FROM compliance_documents WHERE doc_type='insurance' AND is_active")
        ).scalar_one()
        total = conn.execute(
            text("SELECT count(*) FROM compliance_documents WHERE doc_type='insurance'")
        ).scalar_one()
    assert (active, total) == (1, 2)

    vehicle = client.get("/api/vehicles/GJ01XY9876").json()
    insurance = [d for d in vehicle["documents"] if d["doc_type"] == "insurance"][0]
    assert insurance["status"] == "ok"
    assert insurance["valid_until"] == str(date.today() + timedelta(days=400))


def test_reused_event_id_with_a_different_body_is_refused(client):
    assert post(client, intake_event()).status_code == 200
    reused = post(client, intake_event(insurance_days=999))
    assert reused.status_code == 409
    assert reused.json()["error"] == "event_id_reused_with_a_different_payload"


def test_rejected_event_is_stored_and_retried_until_it_works(client):
    bad = intake_event()
    bad["data"]["vehicle"]["reg_number"] = "NOTAPLATE"
    for _ in range(2):
        rejected = post(client, bad)
        assert rejected.status_code == 422
        assert any("reg_number" in e for e in rejected.json()["errors"])
    assert counts() == (0, 0, 1)

    with engine.begin() as conn:
        status, attempts = conn.execute(text("SELECT status, attempts FROM webhook_events")).one()
    assert status == "failed"
    assert attempts == 2  # the same event id was retried, not swallowed as a duplicate

    # A corrected payload is a new event, so it gets a new id.
    fixed = intake_event(event_id="evt-create-fixed")
    assert post(client, fixed).status_code == 200
    assert counts() == (1, 2, 2)


def test_unknown_event_type_is_refused(client):
    event = intake_event()
    event["event"] = "contact.created"
    response = post(client, event)
    assert response.status_code == 422
    assert response.json()["error"] == "unknown_event"


def test_revoked_consent_removes_the_owner_from_the_due_list(client):
    assert post(client, intake_event(insurance_days=10)).status_code == 200
    assert client.get("/api/reminders/due").json()["count"] == 3

    revoked = {
        "event_id": "evt-opt-out-1",
        "event": "consent.recorded",
        "source": "whatsapp",
        "data": {
            "phone": "9000000001",
            "consent": {"reminders": False, "evidence": "owner said band karo, message mat bhejo"},
        },
    }
    assert post(client, revoked).status_code == 200

    due = client.get("/api/reminders/due").json()
    assert due["count"] == 0
    assert due["suppressed_without_consent"] == 3
    everything = client.get("/api/reminders/due?consented_only=false").json()
    assert everything["count"] == 3
    assert everything["items"][0]["consent"] == "revoked"


def test_document_renewed_needs_the_vehicle_first(client):
    renewal = {
        "event_id": "evt-renew-0",
        "event": "document.renewed",
        "source": "whatsapp",
        "data": {
            "reg_number": "RJ14CV0002",
            "document": {"doc_type": "insurance", "valid_until": str(date.today() + timedelta(days=365))},
        },
    }
    missing = post(client, renewal)
    assert missing.status_code == 422
    assert any("no vehicle on record" in e for e in missing.json()["errors"])

    assert post(client, intake_event(event_id="evt-create-2", reg="RJ14CV0002", phone="9000000002")).status_code == 200

    renewal["event_id"] = "evt-renew-1"
    renewed = post(client, renewal)
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["reg_number"] == "RJ14CV0002"

    with engine.begin() as conn:
        active = conn.execute(
            text(
                "SELECT count(*) FROM compliance_documents d JOIN vehicles v ON v.id = d.vehicle_id "
                "WHERE v.reg_number='RJ14CV0002' AND d.doc_type='insurance' AND d.is_active"
            )
        ).scalar_one()
    assert active == 1


def test_invalid_json_is_refused(client):
    raw = b"{not json"
    ts = int(time.time())
    signature = "sha256=" + hmac.new(SECRET.encode(), str(ts).encode() + b"." + raw, hashlib.sha256).hexdigest()
    response = client.post(
        URL,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Gaadi-Timestamp": str(ts),
            "X-Gaadi-Signature": signature,
        },
    )
    assert response.status_code == 400
