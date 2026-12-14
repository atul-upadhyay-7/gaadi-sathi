"""The 30/7/1 cadence: the plan, the transitions, and the lock."""

import json
from datetime import date, timedelta

from sqlalchemy import text

from app.compliance import reminder_plan
from app.db import SessionLocal, engine
from app.delivery import SendResult
from app.scheduler import main as scheduler_main
from app.worker import SEND_LOCK_KEY, run_once


class RecordingChannel:
    name = "recording"

    def __init__(self):
        self.messages = []

    def send(self, message):
        self.messages.append(message)
        return SendResult(ok=True, provider_message_id=f"msg-{len(self.messages)}", response={})


def run_with(channel, **kwargs):
    from app import worker

    original = worker.get_channel
    worker.get_channel = lambda name=None: channel
    try:
        return worker.run_once(**kwargs)
    finally:
        worker.get_channel = original


def create(client, *, reg="MH12AB1234", phone="9876543210", insurance=40, puc=400, consent=True):
    body = {
        "channel": "manual",
        "payload": {
            "owner": {"phone": phone, "name": "Ravi Kumar", "language": "hi"},
            "vehicle": {"reg_number": reg, "vehicle_class": "two_wheeler"},
            "documents": [
                {"doc_type": "insurance", "valid_until": str(date.today() + timedelta(days=insurance))},
                {"doc_type": "puc", "valid_until": str(date.today() + timedelta(days=puc))},
            ],
        },
    }
    if consent is not None:
        body["payload"]["consent"] = {"reminders": consent, "evidence": "said yes"}
    draft = client.post("/api/intake/drafts", json=body).json()
    response = client.post(f"/api/intake/drafts/{draft['id']}/confirm", json={"actor": "test"})
    assert response.status_code == 200, response.text


def stages_of(doc_type="insurance"):
    with engine.begin() as conn:
        return conn.execute(
            text(
                "SELECT r.stage, r.due_on, r.status FROM reminders r "
                "JOIN compliance_documents d ON d.id = r.document_id "
                "WHERE d.doc_type = :t AND d.is_active ORDER BY r.stage DESC"
            ),
            {"t": doc_type},
        ).all()


def test_the_plan_for_a_far_expiry():
    today = date(2026, 12, 14)
    plan = reminder_plan(date(2027, 1, 23), today, (30, 7, 1))
    assert [stage for stage, _ in plan] == [30, 7, 1]
    assert [due for _, due in plan] == [date(2026, 12, 24), date(2027, 1, 16), date(2027, 1, 22)]


def test_the_plan_catches_up_once_for_a_near_expiry():
    today = date(2026, 12, 14)
    plan = reminder_plan(date(2026, 12, 24), today, (30, 7, 1))
    # 30 days before is already past: one nudge today, then 7 and 1 as usual.
    assert plan == [(30, today), (7, date(2026, 12, 17)), (1, date(2026, 12, 23))]


def test_the_plan_never_sends_twice_in_one_day():
    today = date(2026, 12, 14)
    # Expiring in exactly seven days: the 30-day stage catches up today and the
    # 7-day stage would also land today, so only the catch-up goes out.
    assert reminder_plan(date(2026, 12, 21), today, (30, 7, 1)) == [(30, today), (1, date(2026, 12, 20))]


def test_the_plan_for_an_already_expired_document():
    today = date(2026, 12, 14)
    assert reminder_plan(date(2026, 12, 11), today, (30, 7, 1)) == [(30, today)]


def test_confirming_creates_the_whole_cadence(client):
    create(client, insurance=40)
    rows = stages_of("insurance")
    assert [row[0] for row in rows] == [30, 7, 1]
    assert [row[1] for row in rows] == [
        date.today() + timedelta(days=10),
        date.today() + timedelta(days=33),
        date.today() + timedelta(days=39),
    ]
    assert {row[2] for row in rows} == {"pending"}


def test_each_stage_goes_out_on_its_own_day(client):
    create(client, insurance=40)
    channel = RecordingChannel()

    # The 30-day nudge for a document expiring in 40 days is due in ten days.
    first = run_with(channel, today=date.today() + timedelta(days=10))
    assert first["sent"] == 1
    assert [row[2] for row in stages_of("insurance")] == ["sent", "pending", "pending"]

    # Three days later the 7-day nudge is due, and the 1-day one is not.
    second = run_with(channel, today=date.today() + timedelta(days=33))
    assert second["sent"] == 1
    assert [row[2] for row in stages_of("insurance")] == ["sent", "sent", "pending"]

    third = run_with(channel, today=date.today() + timedelta(days=39))
    assert third["sent"] == 1
    assert [row[2] for row in stages_of("insurance")] == ["sent", "sent", "sent"]

    fourth = run_with(channel, today=date.today() + timedelta(days=45))
    assert fourth["sent"] == 0
    assert len(channel.messages) == 3


def test_a_later_stage_is_never_sent_early(client):
    create(client, insurance=40)
    channel = RecordingChannel()
    run_with(channel, today=date.today() + timedelta(days=10))
    assert len(channel.messages) == 1
    assert [row[2] for row in stages_of("insurance")] == ["sent", "pending", "pending"]


def test_replacing_a_document_supersedes_every_pending_stage(client):
    create(client, insurance=40)
    renewal = client.post(
        "/api/vehicles/MH12AB1234/documents",
        json={"doc_type": "insurance", "valid_until": str(date.today() + timedelta(days=400))},
    )
    assert renewal.status_code == 201, renewal.text

    with engine.begin() as conn:
        old = conn.execute(
            text(
                "SELECT r.status, count(*) FROM reminders r "
                "JOIN compliance_documents d ON d.id = r.document_id "
                "WHERE d.doc_type = 'insurance' AND NOT d.is_active GROUP BY r.status"
            )
        ).all()
        new = conn.execute(
            text(
                "SELECT r.status, count(*) FROM reminders r "
                "JOIN compliance_documents d ON d.id = r.document_id "
                "WHERE d.doc_type = 'insurance' AND d.is_active GROUP BY r.status"
            )
        ).all()
    assert old == [("superseded", 3)]
    assert new == [("pending", 3)]


def test_opting_out_cancels_every_stage(client):
    create(client, insurance=40)
    assert stages_of("insurance")[0][2] == "pending"

    from app.intake import record_consent
    from app.models import Owner

    session = SessionLocal()
    try:
        owner = session.execute(text("SELECT id FROM owners LIMIT 1")).scalar_one()
        record_consent(
            session,
            owner=session.get(Owner, owner),
            reminders=False,
            channel="whatsapp",
            evidence="band karo",
            source_event_id="test-opt-out",
        )
        session.commit()
    finally:
        session.close()

    channel = RecordingChannel()
    summary = run_with(channel)
    assert summary["cancelled"] == 6  # three stages for insurance, three for PUC
    assert channel.messages == []
    assert {row[2] for row in stages_of("insurance")} == {"cancelled"}


def test_only_one_pass_runs_at_a_time(client):
    create(client, insurance=40)
    holder = engine.connect()
    try:
        assert holder.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": SEND_LOCK_KEY}).scalar() is True
        channel = RecordingChannel()
        summary = run_with(channel)
        assert summary["locked"] is True
        assert summary["sent"] == 0
        assert channel.messages == []
        holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": SEND_LOCK_KEY})
        holder.commit()
    finally:
        holder.close()

    after = run_with(RecordingChannel(), today=date.today() + timedelta(days=10))
    assert after["locked"] is False
    assert after["sent"] == 1


def test_the_scheduler_runs_the_passes_it_is_told_to(client, capsys):
    create(client, insurance=40)
    assert scheduler_main(["--every", "1", "--max-passes", "2", "--dry-run"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 2
    first, second = (json.loads(line) for line in lines)
    assert (first["pass"], second["pass"]) == (1, 2)
    assert first["dry_run"] is True
    assert first["locked"] is False
