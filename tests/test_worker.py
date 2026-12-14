"""The send path: queue, render, send, record, retry, stop."""

from datetime import date, timedelta

from sqlalchemy import text

from app.config import get_settings
from app.db import engine
from app.delivery import SendResult
from app.render import render_nudge


class RecordingChannel:
    """Stands in for a real channel and remembers what it was asked to send."""

    name = "recording"

    def __init__(self, fail_times: int = 0):
        self.messages = []
        self.fail_times = fail_times

    def send(self, message):
        self.messages.append(message)
        if self.fail_times > 0:
            self.fail_times -= 1
            return SendResult(ok=False, error="channel is down")
        return SendResult(ok=True, provider_message_id=f"msg-{len(self.messages)}", response={"accepted": True})


def run_once_channel(channel, **kwargs):
    """run_once with an injected channel (the CLI path takes a channel name)."""
    from app import worker

    original = worker.get_channel
    worker.get_channel = lambda name=None: channel
    try:
        return worker.run_once(**kwargs)
    finally:
        worker.get_channel = original


def payload(reg="MH12AB1234", phone="9876543210", insurance=10, puc=200, licence=None, consent=True, language="hi"):
    documents = [
        {"doc_type": "insurance", "valid_until": str(date.today() + timedelta(days=insurance))},
        {"doc_type": "puc", "valid_until": str(date.today() + timedelta(days=puc))},
    ]
    if licence is not None:
        documents.append({"doc_type": "licence", "valid_until": str(date.today() + timedelta(days=licence))})
    body = {
        "channel": "manual",
        "payload": {
            "owner": {"phone": phone, "name": "Ravi Kumar", "language": language},
            "vehicle": {"reg_number": reg, "vehicle_class": "two_wheeler"},
            "documents": documents,
        },
    }
    if consent is not None:
        body["payload"]["consent"] = {"reminders": consent, "evidence": "said yes on the call", "language": language}
    return body


def create(client, **kwargs):
    response = client.post("/api/intake/drafts", json=payload(**kwargs))
    assert response.status_code == 201, response.text
    draft = response.json()
    confirmed = client.post(f"/api/intake/drafts/{draft['id']}/confirm", json={"actor": "test"})
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def reminder_statuses(doc_type="insurance", stage=None):
    """Status counts for one document type and stage: the cadence has three rows."""
    query = (
        "SELECT r.status, count(*) FROM reminders r "
        "JOIN compliance_documents d ON d.id = r.document_id "
        "WHERE d.doc_type = :doc_type"
    )
    params = {"doc_type": doc_type}
    if stage is not None:
        query += " AND r.stage = :stage"
        params["stage"] = stage
    with engine.begin() as conn:
        return dict(conn.execute(text(query + " GROUP BY r.status"), params).all())


def attempts():
    with engine.begin() as conn:
        return conn.execute(
            text("SELECT channel, attempt_no, status, provider_message_id, error, language FROM delivery_attempts ORDER BY attempt_no")
        ).all()


def test_licence_expiry_reaches_the_queue(client):
    create(client, reg="GJ01XY9876", phone="9000000001", insurance=200, puc=200, licence=20)

    due = client.get("/api/reminders/due?within_days=30").json()
    licence = [item for item in due["items"] if item["doc_type"] == "licence"]
    assert len(licence) == 3  # the whole cadence for a licence expiring in 20 days
    assert {item["stage"] for item in licence} == {30, 7, 1}
    assert {item["subject"] for item in licence} == {"owner"}
    assert {item["reg_number"] for item in licence} == {None}
    assert licence[0]["owner_name"] == "Ravi Kumar"

    vehicle_docs = [item for item in due["items"] if item["subject"] == "vehicle"]
    assert vehicle_docs == []


def test_worker_sends_a_hindi_nudge_and_records_the_attempt(client):
    create(client, insurance=10, language="hi")
    channel = RecordingChannel()

    summary = run_once_channel(channel)

    assert summary["sent"] == 1
    assert len(channel.messages) == 1
    message = channel.messages[0]
    assert message.recipient == "+919876543210"
    assert "बीमा" in message.text
    assert "MH12AB1234" in message.text

    rows = attempts()
    assert len(rows) == 1
    assert rows[0][0] == "recording"
    assert rows[0][2] == "sent"
    assert rows[0][3] == "msg-1"
    assert rows[0][5] == "hi"
    assert reminder_statuses("insurance", stage=30) == {"sent": 1}
    assert reminder_statuses("insurance", stage=7) == {"pending": 1}
    assert reminder_statuses("insurance", stage=1) == {"pending": 1}


def test_english_owner_gets_english(client):
    create(client, reg="RJ14CV0002", phone="9000000002", insurance=15, language="en")
    channel = RecordingChannel()
    run_once_channel(channel)
    assert "insurance" in channel.messages[0].text
    assert "Reply STOP" in channel.messages[0].text


def test_a_failed_send_is_recorded_and_waits_before_retrying(client):
    create(client, insurance=10)
    failing = RecordingChannel(fail_times=1)

    first = run_once_channel(failing)
    assert first["failed"] == 1
    assert first["sent"] == 0
    assert reminder_statuses("insurance", stage=30) == {"pending": 1}
    rows = attempts()
    assert rows[0][2] == "failed"
    assert rows[0][4] == "channel is down"

    # Immediately again: the retry window has not passed, so nothing is tried.
    second = run_once_channel(RecordingChannel())
    assert second["skipped"] == 1
    assert second["sent"] == 0
    assert len(attempts()) == 1

    # Pretend the backoff has passed.
    with engine.begin() as conn:
        conn.execute(text("UPDATE delivery_attempts SET created_at = now() - interval '1 hour'"))
    third = run_once_channel(RecordingChannel())
    assert third["sent"] == 1
    assert [row[2] for row in attempts()] == ["failed", "sent"]
    assert reminder_statuses("insurance", stage=30) == {"sent": 1}


def test_it_gives_up_after_the_last_attempt(client):
    settings = get_settings()
    original = settings.delivery_max_attempts
    settings.delivery_max_attempts = 1
    try:
        create(client, insurance=10)
        summary = run_once_channel(RecordingChannel(fail_times=1))
        assert summary["failed"] == 1
        assert reminder_statuses("insurance", stage=30) == {"failed": 1}

        # Given up on: it leaves the queue rather than being retried forever.
        again = run_once_channel(RecordingChannel())
        assert again["sent"] == 0
        assert again["considered"] == 0
        assert len(attempts()) == 1
    finally:
        settings.delivery_max_attempts = original


def test_opt_out_cancels_pending_nudges(client):
    create(client, insurance=10)
    opt_out = {
        "event_id": "evt-opt-out-worker",
        "event": "consent.recorded",
        "source": "whatsapp",
        "data": {"phone": "9876543210", "consent": {"reminders": False, "evidence": "band karo"}},
    }
    import hashlib
    import hmac
    import json
    import time

    raw = json.dumps(opt_out, separators=(",", ":"), sort_keys=True).encode()
    ts = int(time.time())
    signature = "sha256=" + hmac.new(
        b"test-secret", str(ts).encode() + b"." + raw, hashlib.sha256
    ).hexdigest()
    response = client.post(
        "/api/webhooks/intake",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Gaadi-Timestamp": str(ts),
            "X-Gaadi-Signature": signature,
        },
    )
    assert response.status_code == 200, response.text

    channel = RecordingChannel()
    summary = run_once_channel(channel)
    assert summary["cancelled"] == 6  # three stages for insurance, three for PUC
    assert summary["sent"] == 0
    assert channel.messages == []
    assert reminder_statuses("insurance", stage=30) == {"cancelled": 1}


def test_no_consent_means_no_send(client):
    create(client, insurance=10, consent=None)
    channel = RecordingChannel()
    summary = run_once_channel(channel)
    assert summary["considered"] == 0
    assert channel.messages == []
    assert attempts() == []


def test_dry_run_writes_nothing(client):
    create(client, insurance=10)
    channel = RecordingChannel()
    summary = run_once_channel(channel, dry_run=True)
    assert summary["dry_run"] is True
    assert summary["previews"] and "बीमा" in summary["previews"][0]["text"]
    assert channel.messages == []
    assert attempts() == []
    assert reminder_statuses("insurance", stage=30) == {"pending": 1}


def test_controlled_clock_decides_what_is_due(client):
    create(client, insurance=10)
    channel = RecordingChannel()
    summary = run_once_channel(channel, today=date.today() - timedelta(days=60))
    assert summary["considered"] == 0
    assert channel.messages == []


def test_render_switches_language_and_handles_an_expired_document():
    today = date(2026, 12, 14)
    lang, title, text = render_nudge(
        doc_type="puc",
        reg_number="MH12AB1234",
        valid_until=date(2026, 12, 20),
        today=today,
        owner_name="Meera",
        language="hi",
    )
    assert lang == "hi"
    assert "6 दिन बाकी" in text
    assert "MH12AB1234" in text

    lang, title, text = render_nudge(
        doc_type="insurance",
        reg_number=None,
        valid_until=date(2026, 12, 4),
        today=today,
        owner_name=None,
        language="en",
    )
    assert lang == "en"
    assert "expired on 2026-12-04, 10 days ago" in text
    assert "for None" not in text


class ExplodingChannel:
    name = "exploding"

    def send(self, message):
        raise RuntimeError("boom")


def test_an_adapter_crash_is_recorded_as_a_failed_attempt(client):
    create(client, insurance=10)
    summary = run_once_channel(ExplodingChannel())
    assert summary["failed"] == 1
    rows = attempts()
    assert rows[0][2] == "failed"
    assert "boom" in rows[0][4]
    assert reminder_statuses("insurance", stage=30) == {"pending": 1}
