#!/usr/bin/env bash
# Start, stop or check a background scheduler for local use.
#
#   ./scripts/run_scheduler.sh start     # EVERY=300 by default
#   EVERY=60 ./scripts/run_scheduler.sh start
#   ./scripts/run_scheduler.sh status
#   ./scripts/run_scheduler.sh stop
set -euo pipefail
cd "$(dirname "$0")/.."

PID_FILE=var/scheduler.pid
LOG_FILE=var/worker.log
mkdir -p var

case "${1:-start}" in
  start)
    if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
      echo "already running: pid $(cat "$PID_FILE")"
      exit 0
    fi
    nohup python3 -m app.scheduler --every "${EVERY:-300}" --log-file "$LOG_FILE" \
      >> "$LOG_FILE" 2>&1 &
    echo $! > "$PID_FILE"
    echo "scheduler started: pid $(cat "$PID_FILE"), log $LOG_FILE"
    ;;
  stop)
    if [ -f "$PID_FILE" ]; then
      kill "$(cat "$PID_FILE")" 2>/dev/null || true
      rm -f "$PID_FILE"
      echo "scheduler stopped"
    else
      echo "not running"
    fi
    ;;
  status)
    if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
      echo "running: pid $(cat "$PID_FILE")"
    else
      echo "not running"
    fi
    ;;
  *)
    echo "usage: $0 start|stop|status" >&2
    exit 2
    ;;
esac
