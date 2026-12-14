"""Input normalisation and validation for intake payloads.

Everything here is channel-agnostic: the same rules apply whether the data
arrives from the dashboard, a WhatsApp message or a Kipps workflow.
"""

import re
from datetime import date, datetime
from typing import Any

from .models import DocType, VehicleClass

# Standard Indian plate: state, RTO, series, number. Also the BH (Bharat) series.
REG_PATTERNS = (
    re.compile(r"^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{4}$"),
    re.compile(r"^[0-9]{2}BH[0-9]{4}[A-Z]{1,2}$"),
)

MAX_YEARS_AHEAD = 30
MAX_YEARS_BEHIND = 20


class FieldErrors(Exception):
    """Raised when a payload cannot be accepted. Holds one message per field."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def normalize_reg_number(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9]", "", str(raw)).upper()
    return cleaned or None


def is_valid_reg_number(reg: str) -> bool:
    return any(p.match(reg) for p in REG_PATTERNS)


def normalize_phone(raw: str | None) -> str | None:
    """Return an E.164-style number, defaulting to India (+91) for 10 digits."""
    if raw is None:
        return None
    digits = re.sub(r"[^0-9+]", "", str(raw))
    if digits.startswith("+"):
        digits = "+" + re.sub(r"[^0-9]", "", digits)
    elif len(digits) == 10 and digits[0] in "6789":
        digits = "+91" + digits
    elif len(digits) == 12 and digits.startswith("91"):
        digits = "+" + digits
    return digits


def is_valid_phone(phone: str) -> bool:
    return bool(re.fullmatch(r"\+[1-9][0-9]{7,14}", phone or ""))


def parse_date(value: Any, field: str, errors: list[str]) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        errors.append(f"{field}: expected a date like 2026-11-30, got {value!r}")
        return None


def _clean_text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] or None


def validate_payload(payload: dict, *, today: date | None = None, require_documents: bool = True) -> dict:
    """Normalise and validate a full intake payload.

    Returns the normalised payload. Raises FieldErrors with every problem found,
    not just the first one, so a WhatsApp reply can list them all at once.
    """
    today = today or date.today()
    errors: list[str] = []

    owner_in = payload.get("owner") or {}
    phone = normalize_phone(owner_in.get("phone"))
    if not phone:
        errors.append("owner.phone: required")
    elif not is_valid_phone(phone):
        errors.append(f"owner.phone: {owner_in.get('phone')!r} is not a usable phone number")

    vehicle_in = payload.get("vehicle") or {}
    reg = normalize_reg_number(vehicle_in.get("reg_number"))
    if not reg:
        errors.append("vehicle.reg_number: required")
    elif not is_valid_reg_number(reg):
        errors.append(f"vehicle.reg_number: {vehicle_in.get('reg_number')!r} is not a valid registration number")

    vehicle_class = _clean_text(vehicle_in.get("vehicle_class"), 16) or VehicleClass.two_wheeler.value
    if vehicle_class not in {c.value for c in VehicleClass}:
        errors.append(f"vehicle.vehicle_class: must be one of {[c.value for c in VehicleClass]}")

    registered_on = parse_date(vehicle_in.get("registered_on"), "vehicle.registered_on", errors)

    docs_in = payload.get("documents") or []
    if not isinstance(docs_in, list):
        errors.append("documents: expected a list")
        docs_in = []

    docs: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(docs_in):
        if not isinstance(raw, dict):
            errors.append(f"documents[{index}]: expected an object")
            continue
        doc_type = _clean_text(raw.get("doc_type"), 16)
        if doc_type not in {d.value for d in DocType}:
            errors.append(f"documents[{index}].doc_type: must be one of {[d.value for d in DocType]}")
            continue
        if doc_type in seen:
            errors.append(f"documents[{index}].doc_type: {doc_type} given twice in one intake")
            continue
        seen.add(doc_type)

        valid_until = parse_date(raw.get("valid_until"), f"documents[{index}].valid_until", errors)
        valid_from = parse_date(raw.get("valid_from"), f"documents[{index}].valid_from", errors)
        if valid_until is None:
            errors.append(f"documents[{index}].valid_until: required for {doc_type}")
            continue
        if valid_from and valid_from > valid_until:
            errors.append(f"documents[{index}]: valid_from {valid_from} is after valid_until {valid_until}")
        if valid_until.year > today.year + MAX_YEARS_AHEAD:
            errors.append(f"documents[{index}].valid_until: {valid_until} looks like a typo")
        if valid_until.year < today.year - MAX_YEARS_BEHIND:
            errors.append(f"documents[{index}].valid_until: {valid_until} is too far in the past")

        docs.append(
            {
                "doc_type": doc_type,
                "identifier": _clean_text(raw.get("identifier"), 80),
                "issuer": _clean_text(raw.get("issuer"), 120),
                "valid_from": valid_from,
                "valid_until": valid_until,
            }
        )

    if require_documents:
        present = {d["doc_type"] for d in docs}
        for required in (DocType.insurance.value, DocType.puc.value):
            if required not in present:
                errors.append(f"documents: {required} is required to put a vehicle on record")

    # Consent is optional on a payload, but when it is sent it must be explicit:
    # a reminder is never sent to someone who did not agree to one.
    consent_in = payload.get("consent") or {}
    consent: dict | None = None
    if consent_in:
        reminders = consent_in.get("reminders")
        if reminders is None:
            errors.append("consent.reminders: required when a consent block is sent")
        elif not isinstance(reminders, bool):
            errors.append("consent.reminders: expected true or false")
        else:
            consent = {
                "reminders": reminders,
                "evidence": _clean_text(consent_in.get("evidence"), 240),
                "language": _clean_text(consent_in.get("language"), 8),
            }

    if errors:
        raise FieldErrors(errors)

    return {
        "owner": {
            "phone": phone,
            "name": _clean_text(owner_in.get("name"), 120),
            "language": _clean_text(owner_in.get("language"), 8) or "hi",
        },
        "vehicle": {
            "reg_number": reg,
            "vehicle_class": vehicle_class,
            "make": _clean_text(vehicle_in.get("make"), 80),
            "model": _clean_text(vehicle_in.get("model"), 80),
            "fuel_type": _clean_text(vehicle_in.get("fuel_type"), 20),
            "registered_on": registered_on,
        },
        "documents": docs,
        "consent": consent,
    }
