#!/usr/bin/env python3
"""Push Gaadi Sathi's due reminders into Kipps.AI as contacts, tags and a stage.

Gaadi Sathi keeps the record and decides what is due. Kipps.AI holds the
contact, the tags the campaign filters on, and the stage a human reads. This
script is the bridge: it reads the local queue and writes the contact side of
Kipps, so a Kipps campaign can pick the owner up from the right stage.

What it does, per due reminder:
  1. creates the custom fields and tags it needs, once, if they are missing;
  2. upserts the owner as a Kipps contact, keyed by phone number;
  3. sets Registration Number, Insurance Expiry, PUC Expiry, Consent On File;
  4. moves Reminder Stage (scheduled -> reminder_30d_sent -> reminder_7d_sent
     -> reminder_1d_sent) and swaps the due tag (insurance-due / puc-due).

What it does not do: send anything. Sending needs a connected Kipps WhatsApp
Business number; this script only writes records.

Usage:
    export KIPPS_API_KEY=...
    export GAADI_API=http://127.0.0.1:8000        # the local app
    python3 scripts/kipps_sync.py --dry-run
    python3 scripts/kipps_sync.py

Auth: Kipps expects the key in an `Authorization: Api-Key <key>` header.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

KIPPS_BASE = os.environ.get("KIPPS_BASE", "https://backend.kipps.ai")
GAADI_API = os.environ.get("GAADI_API", "http://127.0.0.1:8000")
KEY = os.environ.get("KIPPS_API_KEY", "")

FIELDS = [
    ("Registration Number", "text", None),
    ("Insurance Expiry", "date", None),
    ("PUC Expiry", "date", None),
    ("Reminder Stage", "single_select", [
        "intake", "consent_pending", "scheduled",
        "reminder_30d_sent", "reminder_7d_sent", "reminder_1d_sent",
        "renewed", "opted_out",
    ]),
    ("Consent On File", "boolean", None),
]
TAGS = ["gaadi-sathi", "insurance-due", "puc-due", "consent-granted", "renewal-handover"]

STAGE_FOR_DAYS = {30: "reminder_30d_sent", 7: "reminder_7d_sent", 1: "reminder_1d_sent"}


def call(method: str, path: str, body: dict | None = None, base: str = KIPPS_BASE,
         headers: dict | None = None) -> tuple[int, object]:
    """One JSON request. Returns (status, parsed body or raw text)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "gaadi-sathi/1.0")
    if headers is None:
        if not KEY:
            raise SystemExit("KIPPS_API_KEY is not set")
        headers = {"Authorization": "Api-Key " + KEY}
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode()
            try:
                return r.status, json.loads(raw)
            except json.JSONDecodeError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw


def ensure_schema() -> dict[str, str]:
    """Create the custom fields and tags if missing. Returns field name -> id."""
    status, existing = call("GET", "/api/v1/contacts/custom-fields/")
    if status != 200 or not isinstance(existing, list):
        raise SystemExit(f"cannot list custom fields: {status} {existing}")
    ids = {f["name"]: f["id"] for f in existing}
    for name, kind, options in FIELDS:
        if name in ids:
            continue
        body = {"name": name, "type": kind}
        if options:
            body["options"] = options
        status, created = call("POST", "/api/v1/contacts/custom-fields/", body)
        if status != 201:
            raise SystemExit(f"cannot create field {name}: {status} {created}")
        ids[name] = created["id"]
        print(f"created field {name} ({kind})")

    status, have = call("GET", "/api/v1/contacts/tags/")
    have_names = {t["name"] for t in have} if isinstance(have, list) else set()
    for tag in TAGS:
        if tag in have_names:
            continue
        status, created = call("POST", "/api/v1/contacts/tags/", {"name": tag})
        if status != 201:
            raise SystemExit(f"cannot create tag {tag}: {status} {created}")
        print(f"created tag {tag}")
    return ids


def stage_rows() -> list[dict]:
    """Every reminder stage the app holds, with the owner's phone and the document."""
    status, payload = call("GET", "/api/reminders/stages?within_days=40",
                           base=GAADI_API, headers={})
    if status != 200 or not isinstance(payload, dict):
        raise SystemExit(f"cannot read the local queue: {status} {payload}")
    return payload.get("items", [])


def consented_phones() -> set[str]:
    """Owners the app itself considers safe to message (consent on file)."""
    status, payload = call("GET", "/api/reminders/due?within_days=40&consented_only=true",
                           base=GAADI_API, headers={})
    if status != 200 or not isinstance(payload, dict):
        print(f"  note: consent list unavailable ({status}); Consent On File left unset")
        return set()
    phones = set()
    for item in payload.get("items", []):
        phone = item.get("phone") or item.get("owner_phone")
        if phone:
            phones.add(phone)
    return phones


def days_until(due_on: str) -> int:
    from datetime import date
    return (date.fromisoformat(due_on) - date.today()).days


def stage_for(days: int) -> str:
    """Which Kipps stage this reminder sits in, from how far away it is."""
    if days <= 1:
        return "reminder_1d_sent"
    if days <= 7:
        return "reminder_7d_sent"
    if days <= 30:
        return "reminder_30d_sent"
    return "scheduled"


def due_tag_for(doc_type: str) -> str:
    return "insurance-due" if doc_type == "insurance" else "puc-due"


def upsert_contact(field_ids: dict[str, str], owner: dict, stage: str, due_tag: str,
                   dry_run: bool) -> str:
    phone = owner["phone"]
    body = {
        "first_name": owner.get("name") or "Gaadi Sathi owner",
        "phone_number": phone,
        "country_code": "+91",
        "source": "WHATSAPP",
        "tags": ["gaadi-sathi", due_tag] + (["consent-granted"] if owner.get("consent") else []),
        # Keyed by field NAME, not by custom_<id>: the Kipps contact drawer reads
        # names, so id-keyed values are stored and then shown as empty.
        "custom_fields": {
            "Registration Number": owner["registration"],
            "Insurance Expiry": owner.get("insurance_expiry"),
            "PUC Expiry": owner.get("puc_expiry"),
            "Reminder Stage": stage,
            "Consent On File": bool(owner.get("consent")),
        },
    }
    if dry_run:
        print(f"would upsert {phone} stage={stage} tag={due_tag}")
        return "dry-run"
    status, found = call("GET", f"/api/v1/contacts/view-details/{phone}/")
    if status == 200 and isinstance(found, dict) and found.get("id"):
        contact_id = found["id"]
        status, res = call("PATCH", f"/api/v1/contacts/contacts/{contact_id}/", body)
        action = "updated"
    else:
        status, res = call("POST", "/api/v1/contacts/contacts/", body)
        action = "created"
    if status not in (200, 201):
        print(f"  ! {phone}: {status} {res}")
        return "failed"
    print(f"  {action} {phone} stage={stage}")
    return action


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print what would change, write nothing")
    args = ap.parse_args()

    field_ids = ensure_schema()
    rows = stage_rows()
    if not rows:
        print("no reminders in the next 40 days; no contacts touched")
        return 0
    consented = consented_phones()

    seen: set[str] = set()
    for row in rows:
        phone = row.get("phone")
        if not phone or phone in seen:
            continue
        seen.add(phone)
        days = days_until(row["due_on"])
        doc = row.get("doc_type", "")
        owner = {
            "phone": phone,
            "name": row.get("owner_name"),
            "registration": row.get("reg_number"),
            "insurance_expiry": row.get("valid_until") if doc == "insurance" else None,
            "puc_expiry": row.get("valid_until") if doc == "puc" else None,
            "consent": phone in consented,
        }
        print(f"{owner['registration'] or '?'} {doc} in {days} days -> {stage_for(days)}")
        upsert_contact(field_ids, owner, stage_for(days), due_tag_for(doc), args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
