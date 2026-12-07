#!/bin/bash

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BASE_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
DB="$BASE_DIR/data/app_usage.db"
CONF="$BASE_DIR/config/telegram.conf"
STATE_DIR="$BASE_DIR/data/state"
OVERRIDE_FILE="$STATE_DIR/youtube_override.txt"
ALERT_FILE="$STATE_DIR/youtube_4k_alert_sent.txt"
FIRE_DEVICE="192.168.1.14:5555"
DEVICE_NAME="Firestick 4K"
YOUTUBE_PACKAGE="com.amazon.firetv.youtube"
SLATE_RECEIVER="com.doktorigi.slate/.NoticeReceiver"
SLATE_ACTION="com.doktorigi.slate.BROADCAST_MESSAGE"
LOG="/tmp/youtube_restrict_4k.log"

TODAY=$(date '+%Y-%m-%d')
DAY_OF_WEEK=$(date +%u)
CURRENT_MINUTES=$((10#$(date +%H) * 60 + 10#$(date +%M)))

if [ "$DAY_OF_WEEK" -ge 6 ]; then
    LIMIT_MINUTES=120
    CUTOFF_MINUTES=1260
else
    LIMIT_MINUTES=60
    CUTOFF_MINUTES=1230
fi

CUTOFF_TIME="08:30 PM"
[ "$CUTOFF_MINUTES" -eq 1260 ] && CUTOFF_TIME="09:00 PM"

log() {
    echo "$(date '+%F %T') - $*" >> "$LOG"
}

show_slate_notice() {
    local message="$1"
    local message_b64 remote_command result

    message_b64=$(printf '%s' "$message" | base64 | tr -d '\n')
    printf -v remote_command 'am broadcast -n %q -a %q --es message "$(printf %%s %q | base64 -d)"' \
        "$SLATE_RECEIVER" "$SLATE_ACTION" "$message_b64"

    result=$(adb -s "$FIRE_DEVICE" shell "$remote_command" 2>&1)
    if echo "$result" | grep -q "Broadcast completed"; then
        log "Slate notice sent"
        return 0
    fi

    log "Slate notice unavailable: $result"
    return 1
}

adb connect "$FIRE_DEVICE" >/dev/null 2>&1
if ! adb -s "$FIRE_DEVICE" get-state >/dev/null 2>&1; then
    log "Firestick 4K unavailable"
    exit 0
fi

if [ -f "$ALERT_FILE" ] && [ "$(cat "$ALERT_FILE")" != "$TODAY" ]; then
    rm -f "$ALERT_FILE"
fi

sqlite3 "$DB" "
CREATE TABLE IF NOT EXISTS device_app_usage (
    device_name TEXT NOT NULL,
    app_name TEXT NOT NULL,
    usage_date TEXT NOT NULL,
    total_minutes INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_name, app_name, usage_date)
);
" >/dev/null

DEVICE_YT_TOTAL=$(sqlite3 "$DB" "
SELECT COALESCE(SUM(total_minutes),0)
FROM device_app_usage
WHERE device_name='$DEVICE_NAME'
  AND app_name='$YOUTUBE_PACKAGE'
  AND usage_date=date('now','localtime');
" 2>/dev/null)
OLD_STICK_YT_TOTAL=$(sqlite3 "$DB" "
SELECT COALESCE(SUM(total_minutes),0)
FROM usage
WHERE app_name='$YOUTUBE_PACKAGE'
  AND usage_date=date('now','localtime');
" 2>/dev/null)
SAMSUNG_YT_TOTAL=$(sqlite3 "$DB" "
SELECT COALESCE(SUM(visible),0)
FROM tv_app_activity_minute
WHERE app_id='111299001912'
  AND date(minute_start,'unixepoch','localtime')=date('now','localtime');
" 2>/dev/null)

[[ "$DEVICE_YT_TOTAL" =~ ^[0-9]+$ ]] || DEVICE_YT_TOTAL=0
[[ "$OLD_STICK_YT_TOTAL" =~ ^[0-9]+$ ]] || OLD_STICK_YT_TOTAL=0
[[ "$SAMSUNG_YT_TOTAL" =~ ^[0-9]+$ ]] || SAMSUNG_YT_TOTAL=0
YT_TOTAL=$((DEVICE_YT_TOTAL + OLD_STICK_YT_TOTAL + SAMSUNG_YT_TOTAL))

EXTRA_MINUTES=0
if [ -f "$OVERRIDE_FILE" ]; then
    IFS='|' read -r OVERRIDE_DATE OVERRIDE_MINUTES < "$OVERRIDE_FILE"
    if [ "$OVERRIDE_DATE" = "$TODAY" ] &&
       [[ "$OVERRIDE_MINUTES" =~ ^[0-9]+$ ]]; then
        EXTRA_MINUTES=$OVERRIDE_MINUTES
    else
        rm -f "$OVERRIDE_FILE"
        log "Old or invalid daily extension removed"
    fi
fi

EFFECTIVE_LIMIT=$((LIMIT_MINUTES + EXTRA_MINUTES))
REMAINING=$((EFFECTIVE_LIMIT - YT_TOTAL))
EXTENSION_ACTIVE=0
if [ "$EXTRA_MINUTES" -gt 0 ] &&
   [ "$YT_TOTAL" -lt "$EFFECTIVE_LIMIT" ]; then
    EXTENSION_ACTIVE=1
fi

CURRENT=$(adb -s "$FIRE_DEVICE" shell dumpsys activity activities 2>/dev/null |
    grep mResumedActivity | head -1)

if echo "$CURRENT" | grep -q "$YOUTUBE_PACKAGE"; then
    if [ "$YT_TOTAL" -ge "$EFFECTIVE_LIMIT" ] &&
       [ ! -f "$ALERT_FILE" ]; then
        if [ -f "$CONF" ]; then
            source "$CONF"
            MESSAGE="🚫 YouTube daily limit reached — ${DEVICE_NAME}

This device: ${DEVICE_YT_TOTAL} minutes
Shared YouTube usage across monitored screens: ${YT_TOTAL} minutes
Shared daily limit: ${EFFECTIVE_LIMIT} minutes"
            if [ -n "$BOT_TOKEN" ] && [ -n "$CHAT_ID" ] &&
               curl -fsS -X POST \
                   "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
                   -d "chat_id=${CHAT_ID}" \
                   --data-urlencode "text=${MESSAGE}" -o /dev/null; then
                log "Device-specific daily limit Telegram message sent"
                echo "$TODAY" > "$ALERT_FILE"
            else
                log "Daily limit Telegram message failed or credentials missing"
            fi
        else
            log "Telegram config missing; daily limit alert not sent"
        fi
    fi

    BLOCK_REASON=""

    if [ "$EXTENSION_ACTIVE" -eq 1 ]; then
        : # Extra allowance bypasses the evening cutoff while it remains.
    elif [ "$YT_TOTAL" -ge "$EFFECTIVE_LIMIT" ]; then
        BLOCK_REASON="SHARED DAILY LIMIT"
    elif [ "$CURRENT_MINUTES" -ge "$CUTOFF_MINUTES" ]; then
        BLOCK_REASON="EVENING CUTOFF"
    fi

    if [ -n "$BLOCK_REASON" ]; then
        adb -s "$FIRE_DEVICE" shell am force-stop "$YOUTUBE_PACKAGE"
        adb -s "$FIRE_DEVICE" shell input keyevent 3
        log "YouTube closed by $BLOCK_REASON; combined usage ${YT_TOTAL}/${EFFECTIVE_LIMIT}"

        sleep 4
        if [ "$BLOCK_REASON" = "SHARED DAILY LIMIT" ]; then
            NOTICE="🚫 YouTube time is over on Firestick 4K.

Usage on this stick: ${DEVICE_YT_TOTAL} minutes
Shared YouTube usage: ${YT_TOTAL}/${EFFECTIVE_LIMIT} minutes."
        else
            NOTICE="🌙 YouTube is blocked on Firestick 4K after ${CUTOFF_TIME}."
        fi

        show_slate_notice "$NOTICE" || true
    elif [ "$REMAINING" -gt 0 ] && [ "$REMAINING" -le 25 ] &&
         [ $((REMAINING % 5)) -eq 0 ]; then
        COUNTDOWN_FILE="$STATE_DIR/youtube_4k_countdown_${REMAINING}_sent.txt"
        if [ ! -f "$COUNTDOWN_FILE" ] ||
           [ "$(cat "$COUNTDOWN_FILE")" != "$TODAY" ]; then
            NOTICE="⏳ YouTube time check — Firestick 4K

This stick: ${DEVICE_YT_TOTAL} minutes
All monitored screens: ${YT_TOTAL} minutes
Only ${REMAINING} minutes remain in today's shared allowance."
            if show_slate_notice "$NOTICE"; then
                echo "$TODAY" > "$COUNTDOWN_FILE"
            fi
        fi
    fi
fi
