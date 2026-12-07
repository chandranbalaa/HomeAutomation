#!/bin/bash

FIRE_IP="192.168.1.13"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
DB="$ROOT_DIR/data/app_usage.db"
LIMIT_MINUTES=180
LOG="/tmp/soft_warning.log"

adb connect "$FIRE_IP" > /dev/null 2>&1

TOTAL=$(sqlite3 "$DB" "
SELECT IFNULL(SUM(total_minutes),0)
FROM usage
WHERE usage_date=date('now','localtime');
")

if [ "$TOTAL" -ge "$LIMIT_MINUTES" ]; then

    echo "$(date) - Soft warning triggered ($TOTAL mins)" >> "$LOG"

    # Get current foreground app
    CURRENT=$(adb shell dumpsys window 2>/dev/null | grep mCurrentFocus | tail -1)
    PACKAGE=$(echo "$CURRENT" | grep -oE 'u0 [a-zA-Z0-9._]+' | awk '{print $2}')

    # Go to Home (visible warning effect)
    adb shell input keyevent 3
    sleep 3

    # Return back to app if exists
    if [ ! -z "$PACKAGE" ]; then
        adb shell monkey -p "$PACKAGE" -c android.intent.category.LAUNCHER 1 > /dev/null 2>&1
    fi

    # Telegram alert (optional)
    if [ -f "/home/bala/telegram.conf" ]; then
        source /home/bala/telegram.conf
        curl -s -X POST "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
             -d chat_id="${CHAT_ID}" \
             -d text="⚠️ Firestick soft warning: Daily limit exceeded (${TOTAL} minutes)" > /dev/null
    fi

fi
