#!/bin/bash

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
DB="$ROOT_DIR/data/app_usage.db"
STATE_FILE="$ROOT_DIR/data/state/.tracker_state"
FIRE_DEVICE="192.168.1.13:5555"
LOG="/tmp/firestick_tracker.log"

NOW_TS=$(date +%s)

# Load the previous observation.
LAST_APP=""
LAST_TS=$NOW_TS

if [ -f "$STATE_FILE" ]; then
    source "$STATE_FILE"
fi

[[ "${LAST_TS:-}" =~ ^[0-9]+$ ]] || LAST_TS=$NOW_TS
[[ "${LAST_APP:-}" =~ ^[a-zA-Z0-9._]*$ ]] || LAST_APP=""

save_state() {
    printf "LAST_APP='%s'\nLAST_TS=%s\n" "$1" "$2" > "$STATE_FILE.tmp"
    mv "$STATE_FILE.tmp" "$STATE_FILE"
}

# Connect only to the currently used 1080p Fire TV.
adb connect "$FIRE_DEVICE" >/dev/null 2>&1

if ! adb -s "$FIRE_DEVICE" get-state >/dev/null 2>&1; then
    echo "$(date) - Fire TV unavailable; resetting tracking state" >> "$LOG"
    save_state "" "$NOW_TS"
    exit 0
fi

# Do not count time while the TV is asleep.
if ! adb -s "$FIRE_DEVICE" shell dumpsys power 2>/dev/null |
     grep -q "mWakefulness=Awake"; then
    echo "$(date) - Screen OFF" >> "$LOG"
    save_state "" "$NOW_TS"
    exit 0
fi

# Read the current foreground package.
APP=$(adb -s "$FIRE_DEVICE" shell dumpsys activity activities 2>/dev/null |
    grep mResumedActivity | head -1)

PACKAGE=$(echo "$APP" |
    grep -oE '[a-zA-Z0-9._]+/[a-zA-Z0-9._]+' |
    head -1 | cut -d/ -f1)

[[ "$PACKAGE" =~ ^[a-zA-Z0-9._]+$ ]] || PACKAGE=""

# Calculate elapsed time since the previous observation.
ELAPSED_SEC=$((NOW_TS - LAST_TS))
(( ELAPSED_SEC < 0 )) && ELAPSED_SEC=0

# Avoid attributing a long Pi/ADB outage to one app.
if (( ELAPSED_SEC > 180 )); then
    ELAPSED_SEC=180
    LONG_GAP=1
else
    LONG_GAP=0
fi

ELAPSED_MIN=$((ELAPSED_SEC / 60))

# Credit the app observed during the previous interval.
# This also correctly accounts for an app transition.
if [ -n "$LAST_APP" ] && (( ELAPSED_MIN > 0 )); then
    USAGE_DATE=$(date -d "@$LAST_TS" "+%Y-%m-%d")

    sqlite3 "$DB" "
    INSERT INTO usage (app_name, usage_date, total_minutes)
    VALUES ('$LAST_APP', '$USAGE_DATE', $ELAPSED_MIN)
    ON CONFLICT(app_name, usage_date)
    DO UPDATE SET total_minutes = total_minutes + $ELAPSED_MIN;
    "

    echo "$(date) - Added $ELAPSED_MIN min to $LAST_APP" >> "$LOG"
fi

# Ignore system apps, but never leave stale tracking state behind.
case "$PACKAGE" in
    ""|com.amazon.tv.launcher|com.amazon.cloud9|android|com.amazon.tv.settings.v2|com.amazon.venezia|com.amazon.tv.parentalcontrols)
        save_state "" "$NOW_TS"
        ;;
    *)
        if [ "$PACKAGE" = "$LAST_APP" ] && [ "$LONG_GAP" -eq 0 ]; then
            NEXT_TS=$((LAST_TS + ELAPSED_MIN * 60))
        else
            NEXT_TS=$NOW_TS
        fi

        save_state "$PACKAGE" "$NEXT_TS"
        ;;
esac

# Preserve existing 90-day database cleanup.
sqlite3 "$DB" "
DELETE FROM usage
WHERE usage_date < date('now','-90 days');
"
