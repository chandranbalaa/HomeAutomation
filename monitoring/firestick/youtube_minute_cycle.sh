#!/bin/bash

BASE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
LOG="/tmp/youtube_minute_cycle.log"

# Never allow two cycles to overlap.
exec 9>/tmp/youtube_minute_cycle.lock
flock -n 9 || exit 0

run_job() {
    local SCRIPT="$1"
    echo "$(date '+%F %T') - Starting $SCRIPT" >> "$LOG"

    if bash "$BASE/$SCRIPT"; then
        echo "$(date '+%F %T') - Completed $SCRIPT" >> "$LOG"
    else
        echo "$(date '+%F %T') - ERROR in $SCRIPT (exit $?)" >> "$LOG"
    fi
}

# Record both devices before enforcing the shared YouTube limit.
run_job firestick_tracker.sh
run_job firestick_tracker_4k.sh
run_job youtube_restrict.sh
run_job youtube_restrict_4k.sh
run_job youtube_session_warning.sh
run_job youtube_session_warning_4k.sh
run_job youtube_status_publisher.sh
