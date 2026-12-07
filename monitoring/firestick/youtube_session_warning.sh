#!/bin/bash

FIRE="192.168.1.13:5555"
PKG="com.amazon.firetv.youtube"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
STATE="$ROOT_DIR/data/state/.youtube_session_state"
LOG="/tmp/youtube_session_warning.log"
LIMIT=1800

# Don't reset the timer if Fire TV is unreachable.
adb connect "$FIRE" >/dev/null 2>&1
if ! adb -s "$FIRE" get-state >/dev/null 2>&1; then
    echo "$(date) - Fire TV unavailable; retaining session state" >> "$LOG"
    exit 0
fi

APP=$(adb -s "$FIRE" shell dumpsys activity activities 2>/dev/null |
    sed -n 's/.*mResumedActivity:.* u[0-9]* \([^/ ]*\)\/.*/\1/p' |
    head -1)

NOW=$(date +%s)

if [ "$APP" != "$PKG" ]; then
    rm -f "$STATE"
    exit 0
fi

if [ -f "$STATE" ]; then
    source "$STATE"
else
    START_TS=$NOW
    WARNED=0
fi

ELAPSED=$((NOW - START_TS))

if [ "$ELAPSED" -ge "$LIMIT" ] && [ "$WARNED" -eq 0 ]; then
    MESSAGE="YouTube break time! You have been watching for 30 minutes. Please finish this video and take a break."

    RESULT=$(adb -s "$FIRE" shell "am broadcast -n com.doktorigi.slate/.NoticeReceiver -a com.doktorigi.slate.SHOW_NOTICE --es message '$MESSAGE'" 2>&1)

    if echo "$RESULT" | grep -q "Broadcast completed"; then
        WARNED=0
        START_TS=$NOW
        echo "$(date) - 1-minute YouTube warning sent" >> "$LOG"
    else
        echo "$(date) - Warning delivery failed: $RESULT" >> "$LOG"
    fi
fi

{
    echo "START_TS=$START_TS"
    echo "WARNED=$WARNED"
} > "$STATE.tmp"

mv "$STATE.tmp" "$STATE"
