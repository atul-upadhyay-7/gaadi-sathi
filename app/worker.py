"""The send path: take what is due, render it, send it, record the attempt.

    python3 -m app.worker --once                  # one pass, real sends
    python3 -m app.worker --once --dry-run        # show what would go out
    python3 -m app.worker --once --today 2026-12-20   # controlled clock
    python3 -m app.worker --interval 300          # keep running

Each try writes a delivery_attempts row whether it worked or not. Retry timing
is derived from those rows, so nothing about a failure lives only in memory.
"""

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal, engine
from .delivery import DeliveryNotConfigured, OutboundMessage, SendResult, get_channel
from .models import ConsentStatus, DeliveryAttempt, Reminder
from .queue import due_items, sendable
from .render import render_nudge


def _now() -> datetime:
    return datetime.now(timezone.utc)


def attempts_for(session: Session, reminder_id) -> list[DeliveryAttempt]:
    return session.execute(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.reminder_id == reminder_id)
        .order_by(DeliveryAttempt.attempt_no)
    ).scalars().all()


def next_attempt_at(attempts: list[DeliveryAttempt]) -> datetime | None:
    """When a failed reminder may be tried again. None means now."""
    if not attempts:
        return None
    last = attempts[-1]
    if last.status == "sent":
        return None
    settings = get_settings()
    delay = settings.delivery_retry_base_minutes * (2 ** (len(attempts) - 1))
    return last.created_at + timedelta(minutes=delay)


def cancel_opt_outs(session: Session, *, today: date) -> int:
    """An owner who opted out has their pending nudges cancelled, not sent."""
    revoked = [
        item for item in due_items(session, today=today, within_days=None)
        if item.consent == ConsentStatus.revoked.value
    ]
    for item in revoked:
        reminder = session.get(Reminder, item.reminder_id)
        if reminder is not None and reminder.status == "pending":
            reminder.status = "cancelled"
    if revoked:
        session.commit()
    return len(revoked)


# Any constant works: it only has to be the same in every worker process.
SEND_LOCK_KEY = 907201


def _try_lock():
    """Take the send lock on its own connection.

    It has to be a dedicated connection: a session-level advisory lock belongs to
    the connection that took it, and the pass commits between messages, which
    hands that connection back to the pool. Unlocking then could run on a
    different connection and leave the lock held for good.
    """
    connection = engine.connect()
    acquired = bool(connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": SEND_LOCK_KEY}).scalar())
    if not acquired:
        connection.close()
        return None
    return connection


def _release_lock(connection) -> None:
    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SEND_LOCK_KEY})
    connection.close()


def run_once(
    *,
    today: date | None = None,
    channel_name: str | None = None,
    dry_run: bool = False,
    limit: int | None = None,
    session: Session | None = None,
) -> dict:
    """One pass over the queue. Returns a summary of what happened.

    Only one pass runs at a time: a Postgres advisory lock is held for the
    duration, so a scheduler and a manual run cannot send the same nudge twice.
    """
    settings = get_settings()
    today = today or date.today()
    own_session = session is None
    session = session or SessionLocal()
    lock = None

    try:
        lock = _try_lock()
        if lock is None:
            return {
                "today": today.isoformat(),
                "channel": channel_name or settings.delivery_channel,
                "dry_run": dry_run,
                "locked": True,
                "considered": 0,
                "sent": 0,
                "failed": 0,
                "skipped": 0,
                "cancelled": 0,
                "previews": [],
            }

        if dry_run:
            cancelled = len(
                [i for i in due_items(session, today=today, within_days=None)
                 if i.consent == ConsentStatus.revoked.value]
            )
        else:
            cancelled = cancel_opt_outs(session, today=today)

        channel = get_channel(channel_name)
        # within_days=0: today or overdue, never a nudge that is still in the future.
        items = sendable(due_items(session, today=today, within_days=0))

        sent = failed = skipped = 0
        previews: list[dict] = []
        now = _now()

        for item in items:
            if limit is not None and (sent + failed) >= limit:
                break
            attempts = attempts_for(session, item.reminder_id)

            if len(attempts) >= settings.delivery_max_attempts:
                skipped += 1
                if not dry_run:
                    reminder = session.get(Reminder, item.reminder_id)
                    reminder.status = "failed"
                    session.commit()
                continue

            retry_at = next_attempt_at(attempts)
            if retry_at is not None and retry_at > now:
                skipped += 1
                continue

            language, title, text = render_nudge(
                doc_type=item.doc_type,
                reg_number=item.reg_number,
                valid_until=item.valid_until,
                today=today,
                owner_name=item.owner_name,
                language=item.language,
            )
            previews.append(
                {
                    "reminder_id": str(item.reminder_id),
                    "to": item.phone,
                    "doc_type": item.doc_type,
                    "reg_number": item.reg_number,
                    "language": language,
                    "title": title,
                    "text": text,
                }
            )
            if dry_run:
                continue

            try:
                result = channel.send(
                    OutboundMessage(
                        recipient=item.phone,
                        text=text,
                        title=title,
                        meta={
                            "reminder_id": str(item.reminder_id),
                            "doc_type": item.doc_type,
                            "reg_number": item.reg_number,
                            "valid_until": item.valid_until.isoformat(),
                        },
                    )
                )
            except Exception as exc:  # noqa: BLE001 - an adapter bug is a failed send, not a lost nudge
                result = SendResult(ok=False, error=f"{type(exc).__name__}: {exc}")
            session.add(
                DeliveryAttempt(
                    reminder_id=item.reminder_id,
                    channel=channel.name,
                    attempt_no=len(attempts) + 1,
                    status="sent" if result.ok else "failed",
                    provider_message_id=result.provider_message_id,
                    provider_response=result.response or {},
                    error=result.error,
                    message_text=text,
                    language=language,
                )
            )
            reminder = session.get(Reminder, item.reminder_id)
            if result.ok:
                reminder.status = "sent"
                sent += 1
            else:
                failed += 1
                if len(attempts) + 1 >= settings.delivery_max_attempts:
                    reminder.status = "failed"
            session.commit()

        return {
            "today": today.isoformat(),
            "channel": channel.name,
            "dry_run": dry_run,
            "locked": False,
            "considered": len(items),
            "sent": sent,
            "failed": failed,
            "skipped": skipped,
            "cancelled": cancelled,
            "previews": previews,
        }
    finally:
        if lock is not None:
            _release_lock(lock)
        if own_session:
            session.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send the due reminders.")
    parser.add_argument("--once", action="store_true", help="one pass, then exit")
    parser.add_argument("--interval", type=int, default=0, help="seconds between passes")
    parser.add_argument("--today", help="controlled clock, YYYY-MM-DD")
    parser.add_argument("--channel", help="outbox, ntfy or kipps (default from settings)")
    parser.add_argument("--dry-run", action="store_true", help="render and report, write nothing")
    parser.add_argument("--limit", type=int, help="send at most this many messages in the pass")
    args = parser.parse_args(argv)

    today = date.fromisoformat(args.today) if args.today else None

    try:
        if args.once or not args.interval:
            summary = run_once(
                today=today, channel_name=args.channel, dry_run=args.dry_run, limit=args.limit
            )
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        while True:
            summary = run_once(
                today=today, channel_name=args.channel, dry_run=args.dry_run, limit=args.limit
            )
            print(json.dumps({k: v for k, v in summary.items() if k != "previews"}, ensure_ascii=False))
            sys.stdout.flush()
            time.sleep(args.interval)
    except DeliveryNotConfigured as exc:
        print(f"delivery is not configured: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
