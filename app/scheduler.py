"""Run the worker on its own: one pass every few minutes, until told to stop.

    python3 -m app.scheduler                          # every 300 seconds
    python3 -m app.scheduler --every 60
    python3 -m app.scheduler --every 5 --max-passes 3 # for a demo
    python3 -m app.scheduler --log-file var/worker.log

Each pass writes one JSON line, so a log file or `journalctl -u
gaadi-sathi-worker` shows exactly what ran and what it did. SIGTERM and SIGINT
finish the pass in flight and exit cleanly, which is what a systemd stop sends.

Two schedulers cannot double-send: every pass takes a Postgres advisory lock
first, and a pass that cannot get it reports ``locked`` and does nothing.
"""

import argparse
import json
import random
import signal
import sys
import time
from datetime import datetime, timezone

from .worker import run_once

_running = True


def _stop(signum, frame) -> None:  # noqa: ARG001 - signal handlers take these
    global _running
    _running = False


def _log(handle, payload: dict) -> None:
    line = json.dumps(payload, ensure_ascii=False)
    print(line, flush=True)
    if handle is not None:
        handle.write(line + "\n")
        handle.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the reminder worker on a cadence.")
    parser.add_argument("--every", type=int, default=300, help="seconds between passes")
    parser.add_argument("--channel", help="outbox, ntfy or kipps (default from settings)")
    parser.add_argument("--dry-run", action="store_true", help="render and report, write nothing")
    parser.add_argument("--max-passes", type=int, default=0, help="stop after this many passes")
    parser.add_argument("--log-file", help="append the pass log here as well as stdout")
    parser.add_argument("--jitter", type=int, default=15, help="seconds of randomness, so restarts do not line up")
    args = parser.parse_args(argv)

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    handle = open(args.log_file, "a", encoding="utf-8") if args.log_file else None
    passes = 0
    try:
        while _running:
            started = time.monotonic()
            try:
                summary = run_once(channel_name=args.channel, dry_run=args.dry_run)
                summary.pop("previews", None)
                _log(handle, {"at": datetime.now(timezone.utc).isoformat(), "pass": passes + 1, **summary})
            except Exception as exc:  # noqa: BLE001 - one bad pass must not stop the loop
                _log(
                    handle,
                    {
                        "at": datetime.now(timezone.utc).isoformat(),
                        "pass": passes + 1,
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                )
            passes += 1
            if args.max_passes and passes >= args.max_passes:
                break
            if not _running:
                break

            wait = max(1, args.every - int(time.monotonic() - started))
            if args.jitter:
                wait += random.randint(0, min(args.jitter, max(1, args.every // 10)))
            slept = 0
            while _running and slept < wait:
                time.sleep(min(1, wait - slept))
                slept += 1
    finally:
        if handle is not None:
            handle.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
