"""Expiry maths. One place decides what counts as expired, due soon or fine."""

from datetime import date, timedelta

from .models import ComplianceDocument, DocType, Vehicle

STATUS_RANK = {"expired": 0, "due_soon": 1, "missing": 2, "ok": 3}

# Documents every vehicle on record is expected to carry.
EXPECTED_DOCS = (DocType.insurance.value, DocType.puc.value)


def document_status(valid_until: date, today: date, due_soon_days: int) -> tuple[str, int]:
    days = (valid_until - today).days
    if days < 0:
        return "expired", days
    if days <= due_soon_days:
        return "due_soon", days
    return "ok", days


def build_report(
    vehicle: Vehicle,
    documents: list[ComplianceDocument],
    today: date,
    due_soon_days: int,
) -> dict:
    """Status of one vehicle: every document with its expiry, plus what is missing."""
    items = []
    for doc in sorted(documents, key=lambda d: (d.doc_type, d.valid_until)):
        status, days = document_status(doc.valid_until, today, due_soon_days)
        items.append(
            {
                "doc_type": doc.doc_type,
                "identifier": doc.identifier,
                "issuer": doc.issuer,
                "valid_from": doc.valid_from.isoformat() if doc.valid_from else None,
                "valid_until": doc.valid_until.isoformat(),
                "days_remaining": days,
                "status": status,
            }
        )

    present = {i["doc_type"] for i in items}
    missing = [t for t in EXPECTED_DOCS if t not in present]

    statuses = [i["status"] for i in items] + ["missing"] * len(missing)
    overall = min(statuses, key=lambda s: STATUS_RANK.get(s, 9)) if statuses else "ok"

    upcoming = [i for i in items if i["status"] in {"expired", "due_soon"}]
    next_due = min(upcoming, key=lambda i: i["valid_until"]) if upcoming else None

    return {
        "vehicle_id": str(vehicle.id),
        "reg_number": vehicle.reg_number,
        "vehicle_class": vehicle.vehicle_class,
        "make": vehicle.make,
        "model": vehicle.model,
        "owner": {
            "name": vehicle.owner.name,
            "phone": vehicle.owner.phone,
        },
        "overall_status": overall,
        "missing_documents": missing,
        "next_due": next_due,
        "documents": items,
        "checked_on": today.isoformat(),
        "due_soon_days": due_soon_days,
    }


def reminder_plan(valid_until: date, today: date, stages: tuple[int, ...]) -> list[tuple[int, date]]:
    """The nudges a document needs: one per stage, at the right date.

    A stage whose date has already passed before the document was confirmed is
    not replayed: the most urgent of those becomes one catch-up nudge today, and
    the older ones are dropped. That way a document expiring in ten days gets a
    nudge today, one at seven days, one at one day, and never three at once. A
    document expiring in exactly seven days gets today's catch-up and the
    one-day nudge, not two messages today.
    """
    plan: list[tuple[int, date]] = []
    caught_up = False
    for stage in stages:
        due = valid_until - timedelta(days=stage)
        if due < today:
            if caught_up:
                continue
            due = today
            caught_up = True
        # Never two nudges for the same document on the same day.
        if plan and due <= plan[-1][1]:
            continue
        plan.append((stage, due))
    return plan
