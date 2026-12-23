# Five-minute walkthrough: what to say and what to show

The form asks for a YouTube link, max five minutes, that "clearly explains your complete setup, specifically UI and backend". Record the screen, talk over it, keep moving. Four minutes thirty is the target, so there is room if something loads slowly.

Before recording: `./scripts/run_local.sh` running, dashboard open at `http://127.0.0.1:8000`, Kipps dashboard open in a second tab on the Contacts page, terminal ready in the repo root, and the Kipps agent page open in a third tab.

---

**0:00–0:25 The problem, in one breath**

Show: the dashboard with three vehicles and their statuses.

Say: Two-wheeler owners in India lose their insurance and PUC because nobody reminds them at the right time. Gaadi Sathi keeps the papers, knows what is due, and nudges the owner in their own language. The record and the decisions are ours. The owner, the contact and the agent are on Kipps.AI.

**0:25–1:15 Intake, and consent that is stored not assumed**

Show: `POST /api/intake/drafts` in the API docs, then the draft, then confirm, then the vehicle appearing in the dashboard. Then open the owner record and point at the consent row.

Say: A draft holds what was told, and nothing reaches the vehicle record until it is confirmed. Confirming twice is safe. Consent is a stored fact: who agreed, in what words, through which channel, and when. No granted consent means no message, and the queue says so out loud: that line at the bottom counts the owners who are due but have no consent on file.

**1:15–2:00 The webhook, and why it is signed**

Show: `docs/webhook-contract.md`, then a `curl` that posts a signed event, then the same vehicle updated and the old reminder retired.

Say: When the conversation already happened somewhere else, the confirmed result arrives here as a signed event: HMAC-SHA256 over the timestamp and the body, a replay window, and the sender's event id as the idempotency key. Create, update and redelivery are all handled: a redelivered event returns the first answer and writes nothing.

**2:00–2:50 The 30/7/1 cadence and the worker**

Show: the stages view, then `python3 -m app.worker --once --dry-run` in the terminal, then a real send over ntfy, then the delivery log.

Say: Every document gets one reminder row per stage, created when the document is confirmed, so the whole schedule is visible before any of it goes out. The worker takes what is due, writes the message in the owner's language, sends it, and records every attempt with its outcome. Failures retry with a doubling backoff. An opt-out cancels the pending nudges before anything is sent.

**2:50–3:40 Kipps: the agent, the contact, the stage**

Show: the Kipps dashboard, the Gaadi Sathi agent and its instructions, then Contacts with the two demo owners, their tags and custom fields, then the Reminder Stage field moving from `scheduled` to `reminder_30d_sent`.

Say: This is where Kipps carries the relationship. The agent asks for the registration number, the two expiry dates and consent, one question at a time. The contact holds the record as custom fields and carries the tags a campaign filters on. The stage is what a human reads: scheduled, then 30-day, 7-day, 1-day, renewed, or opted out.

**3:40–4:10 The bridge**

Show: `scripts/kipps_sync.py --dry-run`, then the real run, then the contact updating in the Kipps dashboard.

Say: This script is the whole bridge. It reads our queue, works out the stage from how many days are left, and writes the Kipps contact: fields, tags, stage. It sends nothing. Sending is Kipps' job once a WhatsApp number is connected.

**4:10–4:40 What is not done, said plainly**

Show: `GET /integrations/whatsapp-user/` returning an empty list, and the WhatsApp connection screen with its price.

Say: No WhatsApp number is connected, so no message leaves Kipps yet. Connecting one costs 999 credits a month after a free 30 days, and Meta takes 24 to 72 hours to approve the display name. That is why the demo channel is ntfy and the Kipps side stops at the contact and the stage. The webhook from Kipps into us is not written either, because their signing rules are not documented.

**4:40–4:55 Close**

Show: the repo README, then the test run `python3 -m pytest tests -q`.

Say: 47 tests against a real Postgres, so the constraints and the retry path are exercised rather than assumed. The README says what is wired and what is not, in the same words as this video.

---

Do not read the README on camera. Do not show the API key. If the Kipps dashboard is slow, cut the 3:40 section down to the dry run and keep moving; the four sections before it are the ones that answer the judging criteria.
