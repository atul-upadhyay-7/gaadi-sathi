from datetime import date, timedelta

from sqlalchemy import text

from app.compliance import document_status
from app.db import engine
from app.validation import normalize_phone, normalize_reg_number


def payload(reg="MH12AB1234", phone="9876543210", insurance_days=200, puc_days=200):
    return {
        "channel": "manual",
        "payload": {
            "owner": {"phone": phone, "name": "Ravi Kumar"},
            "vehicle": {"reg_number": reg, "vehicle_class": "two_wheeler", "make": "Honda"},
            "documents": [
                {"doc_type": "insurance", "valid_until": str(date.today() + timedelta(days=insurance_days))},
                {"doc_type": "puc", "valid_until": str(date.today() + timedelta(days=puc_days))},
            ],
            "consent": {"reminders": True, "evidence": "said yes on the call", "language": "hi"},
        },
    }


def stage(client, body):
    response = client.post("/api/intake/drafts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def confirm(client, draft_id, actor="test"):
    return client.post(f"/api/intake/drafts/{draft_id}/confirm", json={"actor": actor})


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["vehicles"] == 0


def test_nothing_is_on_record_until_confirmed(client):
    draft = stage(client, payload())
    assert draft["state"] == "open"
    assert draft["needs_confirmation"] is True
    assert client.get("/api/vehicles").json()["count"] == 0

    confirmed = confirm(client, draft["id"])
    assert confirmed.status_code == 200, confirmed.text
    vehicles = client.get("/api/vehicles").json()
    assert vehicles["count"] == 1
    assert vehicles["vehicles"][0]["reg_number"] == "MH12AB1234"


def test_confirm_twice_is_idempotent(client):
    draft = stage(client, payload())
    first = confirm(client, draft["id"]).json()
    second = confirm(client, draft["id"]).json()
    assert first["vehicle"]["vehicle_id"] == second["vehicle"]["vehicle_id"]
    assert client.get("/api/vehicles").json()["count"] == 1
    with engine.begin() as conn:
        docs = conn.execute(text("SELECT count(*) FROM compliance_documents")).scalar_one()
    assert docs == 2


def test_invalid_registration_is_refused_at_confirm(client):
    body = payload()
    body["payload"]["vehicle"]["reg_number"] = "NOTAPLATE"
    draft = stage(client, body)
    response = confirm(client, draft["id"])
    assert response.status_code == 422
    errors = response.json()["detail"]["errors"]
    assert any("reg_number" in e for e in errors)
    assert client.get("/api/vehicles").json()["count"] == 0


def test_confirm_requires_insurance_and_puc(client):
    body = payload()
    body["payload"]["documents"] = [
        {"doc_type": "insurance", "valid_until": str(date.today() + timedelta(days=100))}
    ]
    draft = stage(client, body)
    response = confirm(client, draft["id"])
    assert response.status_code == 422
    assert any("puc" in e for e in response.json()["detail"]["errors"])


def test_draft_accepts_partial_data_then_patch(client):
    body = payload()
    body["payload"]["documents"] = []
    draft = stage(client, body)
    patched = client.patch(
        f"/api/intake/drafts/{draft['id']}",
        json={
            "payload": {
                "documents": [
                    {"doc_type": "insurance", "valid_until": str(date.today() + timedelta(days=90))},
                    {"doc_type": "puc", "valid_until": str(date.today() + timedelta(days=95))},
                ]
            }
        },
    )
    assert patched.status_code == 200, patched.text
    assert len(patched.json()["payload"]["documents"]) == 2
    # the earlier sections survive the patch
    assert patched.json()["payload"]["owner"]["phone"] == "9876543210"
    assert confirm(client, draft["id"]).status_code == 200


def test_renewal_replaces_the_active_document(client):
    draft = stage(client, payload(insurance_days=5))
    confirm(client, draft["id"])

    renewal = client.post(
        "/api/vehicles/MH12AB1234/documents",
        json={"doc_type": "insurance", "valid_until": str(date.today() + timedelta(days=365))},
    )
    assert renewal.status_code == 201, renewal.text
    insurance = [d for d in renewal.json()["documents"] if d["doc_type"] == "insurance"]
    assert len(insurance) == 1
    assert insurance[0]["status"] == "ok"

    with engine.begin() as conn:
        active = conn.execute(
            text("SELECT count(*) FROM compliance_documents WHERE doc_type='insurance' AND is_active")
        ).scalar_one()
        total = conn.execute(
            text("SELECT count(*) FROM compliance_documents WHERE doc_type='insurance'")
        ).scalar_one()
    assert active == 1
    assert total == 2  # the old one is kept, just no longer active


def test_expired_draft_cannot_be_confirmed(client):
    draft = stage(client, payload())
    with engine.begin() as conn:
        conn.execute(text("UPDATE intake_drafts SET expires_at = now() - interval '1 hour'"))
    response = confirm(client, draft["id"])
    assert response.status_code == 409
    assert client.get("/api/vehicles").json()["count"] == 0


def test_status_reflects_expiry_windows(client):
    def stage_and_confirm(days, reg):
        return confirm(client, stage(client, payload(reg=reg, insurance_days=days, puc_days=days))["id"])

    assert stage_and_confirm(200, "MH12AB2001").json()["vehicle"]["overall_status"] == "ok"
    assert stage_and_confirm(10, "MH12AB2002").json()["vehicle"]["overall_status"] == "due_soon"
    assert stage_and_confirm(-3, "MH12AB2003").json()["vehicle"]["overall_status"] == "expired"


def test_reminders_are_queued_for_each_document(client):
    draft = stage(client, payload(insurance_days=10, puc_days=400))
    confirm(client, draft["id"])
    due = client.get("/api/reminders/due?within_days=30").json()
    # insurance expires in ten days, so the cadence is one nudge today (the
    # 30-day stage caught up), then 7 days, then 1 day before expiry.
    assert due["count"] == 3
    assert {item["doc_type"] for item in due["items"]} == {"insurance"}
    assert {item["stage"] for item in due["items"]} == {30, 7, 1}
    assert due["items"][0]["reg_number"] == "MH12AB1234"


def test_audit_trail_records_the_confirmation(client):
    draft = stage(client, payload())
    confirm(client, draft["id"], actor="dashboard")
    with engine.begin() as conn:
        actions = [r[0] for r in conn.execute(text("SELECT action FROM audit_events ORDER BY created_at"))]
    assert "draft.created" in actions
    assert "intake.confirmed" in actions


def test_normalisation_helpers():
    assert normalize_reg_number("mh 12 ab-1234") == "MH12AB1234"
    assert normalize_phone("9876543210") == "+919876543210"
    assert normalize_phone("+91 98765 43210") == "+919876543210"


def test_document_status_windows():
    today = date(2026, 1, 1)
    assert document_status(date(2026, 1, 1), today, 30) == ("due_soon", 0)
    assert document_status(date(2025, 12, 31), today, 30) == ("expired", -1)
    assert document_status(date(2026, 3, 1), today, 30) == ("ok", 59)
