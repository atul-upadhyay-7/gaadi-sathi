# The intake webhook

`POST /api/webhooks/intake` is how confirmed data reaches the record when it
arrives from outside the dashboard. One signed event in, one record write, and
a duplicate delivery changes nothing.

This is **our** contract, not Kipps's. The Kipps API spec documents no event
names and no signing rules, so nothing here is claimed to match theirs. What
Kipps sends is translated into this shape by an adapter; see
[Wiring in WhatsApp and Kipps](wiring-whatsapp-and-kipps.md).

## Why a webhook and not a POST to the intake API

The draft-and-confirm endpoints are for a conversation that is still being
corrected. A webhook event is already the confirmation: the owner said yes in
the WhatsApp thread, and the event carries what was agreed. So the event skips
the draft and goes straight to `apply_intake()`, the same function a confirmed
draft uses. There is one writer, so the two paths cannot drift.

## Headers

| header | value |
| --- | --- |
| `X-Gaadi-Timestamp` | unix seconds when the sender signed |
| `X-Gaadi-Signature` | `sha256=<hex>` |
| `Content-Type` | `application/json` |

The signature is `HMAC-SHA256(secret, "<timestamp>" + "." + raw_body)`, hex
encoded. The secret is `WEBHOOK_SECRET`, shared out of band and never in a
repository.

Three checks run before anything is written:

1. both headers are present and the timestamp is unix seconds;
2. the timestamp is within `WEBHOOK_TOLERANCE_SECONDS` (default 300) of now, so
   a captured request cannot be replayed tomorrow;
3. the signature matches, compared in constant time.

With `WEBHOOK_SECRET` unset the endpoint answers `503` and accepts nothing. A
missing secret is a closed door, never an open one.

## Body

```json
{
  "event_id": "wa-7f3c1a9e",
  "event": "intake.confirmed",
  "source": "whatsapp",
  "occurred_at": "2026-12-14T09:00:00+05:30",
  "data": { "...": "shaped by the event type" }
}
```

| field | notes |
| --- | --- |
| `event_id` | the sender's idempotency key: one value per real event, the same value on every retry |
| `event` | `intake.confirmed`, `document.renewed`, or `consent.recorded` |
| `source` | `whatsapp`, `kipps_cms`, `api` or `manual`; stored as the document's source |
| `occurred_at` | optional, when it happened upstream; the record keeps its own confirmation time |
| `data` | the event body, below |

### `intake.confirmed`

Everything needed to put a vehicle on record, plus what the owner agreed to:

```json
{
  "owner": {"phone": "9000000001", "name": "Meera Joshi", "language": "hi"},
  "vehicle": {"reg_number": "GJ01XY9876", "vehicle_class": "two_wheeler", "make": "Honda"},
  "documents": [
    {"doc_type": "insurance", "identifier": "POL-778812", "valid_until": "2027-01-03"},
    {"doc_type": "puc", "valid_until": "2027-06-01"}
  ],
  "consent": {"reminders": true, "evidence": "owner said haan, reminder bhejna", "language": "hi"}
}
```

Validation is the same as the dashboard path: Indian plate formats, E.164
phones, dates that are typos, insurance and PUC required, one document per type
per intake. Every problem comes back at once, not one per retry.

### `document.renewed`

One document against a vehicle that is already on record:

```json
{
  "reg_number": "RJ14CV0002",
  "document": {"doc_type": "insurance", "valid_until": "2027-12-14"},
  "consent": {"reminders": true}
}
```

A vehicle that is not on record is refused with a clear message rather than
invented from a renewal.

### `consent.recorded`

An opt-in or an opt-out on its own, without touching any document:

```json
{"phone": "9000000002", "consent": {"reminders": false, "evidence": "owner said band karo"}}
```

`reminders` is required and must be a boolean. Consent is stored as a row with
the channel, the words the owner used, and the event that carried it; the
newest row for an owner wins. An owner without a granted consent is never
listed by `/api/reminders/due`.

## Responses

| status | when | body |
| --- | --- | --- |
| 200 | processed | `status`, `duplicate`, `reg_number`, `overall_status`, `next_due`, `consent` |
| 200 | duplicate delivery | the first response, with `"duplicate": true` |
| 400 | body is not a JSON object | `detail` |
| 401 | missing or wrong signature | `detail` |
| 409 | timestamp outside the window | `detail` |
| 409 | the same `event_id` with a different body | `error: event_id_reused_with_a_different_payload` |
| 422 | unknown event, or a payload that fails validation | `error`, or `errors[]` with every problem |
| 503 | no `WEBHOOK_SECRET` configured | `detail` |

## Idempotency, exactly

The sender's `event_id` is the key. It is unique in `webhook_events`, and the
row keeps the payload hash, the attempt count, the duplicate count and the
response that was returned.

- **Already processed, same body:** nothing is written. The stored response is
  returned with `"duplicate": true`, and the row's duplicate counter goes up.
  This is the normal case when a sender retries because our `200` was lost.
- **Failed last time, same body:** it is retried, because a `422` may have been
  a transient database problem. The attempt count goes up.
- **Same `event_id`, different body:** `409`. A changed payload is a new event
  and needs a new id; silently overwriting the first one would lose whichever
  of the two was real.

Retry policy for the sender: retry `5xx`, timeouts and network errors with the
same `event_id`; do not retry `4xx` without changing something, except a `409`
on a stale timestamp, which only needs a fresh signature.

## What this does not do

- It does not send anything. Delivery of reminders is the next build step; this
  is the inbound boundary only.
- It does not read photos or voice notes. Media handling is ours to build, and
  the Kipps spec documents no vision endpoint.
- It does not verify that the event came from Kipps specifically. It verifies
  that it came from someone holding the shared secret; which caller that is, is
  a deployment question once the Kipps side is settled.
