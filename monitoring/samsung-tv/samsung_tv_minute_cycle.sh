#!/bin/bash

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
LOG="/tmp/samsung_tv_minute_cycle.log"

exec 9>/tmp/samsung_tv_minute_cycle.lock
flock -n 9 || exit 0

run_notifier_watchdog() {
    if ! /usr/bin/python3 "$SCRIPT_DIR/samsung_tv_notifier_watchdog.py"; then
        echo "$(date '+%F %T') - Samsung notifier watchdog failed" >> "$LOG"
    fi
}

if ! /usr/bin/python3 "$SCRIPT_DIR/samsung_tv_app_tracker.py"; then
    echo "$(date '+%F %T') - Samsung app tracker failed" >> "$LOG"
    run_notifier_watchdog
    exit 1
fi

/usr/bin/python3 "$SCRIPT_DIR/samsung_tv_youtube_restrict.py"
RESTRICTION_STATUS=$?

run_notifier_watchdog

exit "$RESTRICTION_STATUS"
