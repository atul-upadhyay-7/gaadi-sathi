"""Read the vehicle record and add renewals to it."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_session
from ..intake import add_document, vehicle_report
from ..models import DocType, Vehicle
from ..schemas import DocumentIn
from ..validation import FieldErrors, normalize_reg_number, validate_payload

router = APIRouter(prefix="/api/vehicles", tags=["vehicles"])


def _get_vehicle(session: Session, reg_number: str) -> Vehicle:
    reg = normalize_reg_number(reg_number)
    vehicle = session.execute(select(Vehicle).where(Vehicle.reg_number == reg)).scalar_one_or_none()
    if vehicle is None:
        raise HTTPException(status_code=404, detail=f"no vehicle on record for {reg}")
    return vehicle


@router.get("")
def list_vehicles(session: Session = Depends(get_session)) -> dict:
    vehicles = session.execute(select(Vehicle).order_by(Vehicle.reg_number)).scalars().all()
    reports = [vehicle_report(session, v) for v in vehicles]
    counts: dict[str, int] = {}
    for report in reports:
        counts[report["overall_status"]] = counts.get(report["overall_status"], 0) + 1
    return {"count": len(reports), "status_counts": counts, "vehicles": reports}


@router.get("/{reg_number}")
def read_vehicle(reg_number: str, session: Session = Depends(get_session)) -> dict:
    return vehicle_report(session, _get_vehicle(session, reg_number))


@router.get("/{reg_number}/status")
def vehicle_status(reg_number: str, session: Session = Depends(get_session)) -> dict:
    report = vehicle_report(session, _get_vehicle(session, reg_number))
    return {
        "reg_number": report["reg_number"],
        "overall_status": report["overall_status"],
        "missing_documents": report["missing_documents"],
        "next_due": report["next_due"],
        "checked_on": report["checked_on"],
    }


@router.post("/{reg_number}/documents", status_code=201)
def renew_document(
    reg_number: str,
    body: DocumentIn,
    session: Session = Depends(get_session),
) -> dict:
    """Add or replace one document on a vehicle already on record."""
    vehicle = _get_vehicle(session, reg_number)
    raw = body.model_dump(mode="json")
    try:
        payload = validate_payload(
            {
                "owner": {"phone": vehicle.owner.phone, "name": vehicle.owner.name},
                "vehicle": {"reg_number": vehicle.reg_number},
                "documents": [raw],
            },
            today=date.today(),
            require_documents=False,
        )
    except FieldErrors as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from None

    doc = payload["documents"][0]
    if doc["doc_type"] not in {d.value for d in DocType}:
        raise HTTPException(status_code=422, detail="unknown document type")
    add_document(session, vehicle=vehicle, doc=doc, channel="manual", actor="dashboard")
    return vehicle_report(session, vehicle)


@router.get("/{reg_number}/documents")
def list_documents(reg_number: str, session: Session = Depends(get_session)) -> dict:
    report = vehicle_report(session, _get_vehicle(session, reg_number))
    return {"reg_number": report["reg_number"], "documents": report["documents"]}
