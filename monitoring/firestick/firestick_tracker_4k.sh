#!/bin/bash

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
DB="$ROOT_DIR/data/app_usage.db"
STATE_FILE="$ROOT_DIR/data/state/.tracker_state_4k"
FIRE_DEVICE="192.168.1.14:5555"
DEVICE_NAME="Firestick 4K"
LOG="/tmp/firestick_tracker_4k.log"

NOW_TS=$(date +%s)

sqlite3 "$DB" "
CREATE TABLE IF NOT EXISTS device_app_usage (
    device_name TEXT NOT NULL,
    app_name TEXT NOT NULL,
    usage_date TEXT NOT NULL,
    total_minutes INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_name, app_name, usage_date)
);
"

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

adb connect "$FIRE_DEVICE" >/dev/null 2>&1

if ! adb -s "$FIRE_DEVICE" get-state >/dev/null 2>&1; then
    echo "$(date) - Firestick 4K unavailable; resetting tracking state" >> "$LOG"
    save_state "" "$NOW_TS"
    exit 0
fi

if ! adb -s "$FIRE_DEVICE" shell dumpsys power 2>/dev/null |
     grep -q "mWakefulness=Awake"; then
    echo "$(date) - Screen OFF" >> "$LOG"
    save_state "" "$NOW_TS"
    exit 0
fi

APP=$(adb -s "$FIRE_DEVICE" shell dumpsys activity activities 2>/dev/null |
    grep mResumedActivity | head -1)

PACKAGE=$(echo "$APP" |
    grep -oE '[a-zA-Z0-9._]+/[a-zA-Z0-9._]+' |
    head -1 | cut -d/ -f1)

[[ "$PACKAGE" =~ ^[a-zA-Z0-9._]+$ ]] || PACKAGE=""

ELAPSED_SEC=$((NOW_TS - LAST_TS))
(( ELAPSED_SEC < 0 )) && ELAPSED_SEC=0

if (( ELAPSED_SEC > 180 )); then
    ELAPSED_SEC=180
    LONG_GAP=1
else
    LONG_GAP=0
fi

ELAPSED_MIN=$((ELAPSED_SEC / 60))

if [ -n "$LAST_APP" ] && (( ELAPSED_MIN > 0 )); then
    USAGE_DATE=$(date -d "@$LAST_TS" "+%Y-%m-%d")
    sqlite3 "$DB" "
    INSERT INTO device_app_usage (device_name, app_name, usage_date, total_minutes)
    VALUES ('$DEVICE_NAME', '$LAST_APP', '$USAGE_DATE', $ELAPSED_MIN)
    ON CONFLICT(device_name, app_name, usage_date)
    DO UPDATE SET total_minutes = total_minutes + excluded.total_minutes;
    "
    echo "$(date) - Added $ELAPSED_MIN min to $LAST_APP" >> "$LOG"
fi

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

sqlite3 "$DB" "
DELETE FROM device_app_usage
WHERE device_name='$DEVICE_NAME'
  AND usage_date < date('now','localtime','-90 days');
"
