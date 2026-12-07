#!/bin/bash

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BASE_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
DB_PATH="$BASE_DIR/data/app_usage.db"
CONF="$BASE_DIR/config/telegram.conf"

# ---------- Load Telegram credentials ----------
if [ ! -f "$CONF" ]; then
    echo "telegram.conf not found in $BASE_DIR"
    exit 1
fi

source "$CONF"

# ---------- Check DB ----------
if [ ! -f "$DB_PATH" ]; then
    echo "Database not found at $DB_PATH"
    exit 1
fi

# ---------- Today's Usage ----------
TODAY_REPORT=$(sqlite3 "$DB_PATH" "
SELECT 
CASE
    WHEN app_name='com.amazon.firetv.youtube' THEN 'YouTube'
    WHEN app_name='in.startv.hotstar' THEN 'Hotstar'
    WHEN app_name='org.jellyfin.androidtv' THEN 'Jellyfin'
    WHEN app_name='studio.scillarium.ottnavigator' THEN 'OTT Navigator'
    WHEN app_name='com.termux' THEN 'Termux'
    WHEN app_name='com.sportzx.live' THEN 'SportZX'
    ELSE app_name
END
|| ' - ' ||
(total_minutes/60) || 'h ' || (total_minutes%60) || 'm'
FROM usage
WHERE usage_date=date('now','localtime')
ORDER BY total_minutes DESC;
")

[ -z "$TODAY_REPORT" ] && TODAY_REPORT="No usage recorded today."

# ---------- Weekly ----------
WEEKLY_REPORT=$(sqlite3 "$DB_PATH" "
SELECT 
CASE
    WHEN app_name='com.amazon.firetv.youtube' THEN 'YouTube'
    WHEN app_name='in.startv.hotstar' THEN 'Hotstar'
    WHEN app_name='org.jellyfin.androidtv' THEN 'Jellyfin'
    WHEN app_name='studio.scillarium.ottnavigator' THEN 'OTT Navigator'
    WHEN app_name='com.termux' THEN 'Termux'
    WHEN app_name='com.sportzx.live' THEN 'SportZX'
    ELSE app_name
END
|| ' - ' ||
(SUM(total_minutes)/60) || 'h ' || (SUM(total_minutes)%60) || 'm'
FROM usage
WHERE usage_date >= date('now','-6 days','localtime')
GROUP BY app_name
ORDER BY SUM(total_minutes) DESC;
")

[ -z "$WEEKLY_REPORT" ] && WEEKLY_REPORT="No data."

# ---------- Monthly ----------
MONTHLY_REPORT=$(sqlite3 "$DB_PATH" "
SELECT 
CASE
    WHEN app_name='com.amazon.firetv.youtube' THEN 'YouTube'
    WHEN app_name='in.startv.hotstar' THEN 'Hotstar'
    WHEN app_name='org.jellyfin.androidtv' THEN 'Jellyfin'
    WHEN app_name='studio.scillarium.ottnavigator' THEN 'OTT Navigator'
    WHEN app_name='com.termux' THEN 'Termux'
    WHEN app_name='com.sportzx.live' THEN 'SportZX'
    ELSE app_name
END
|| ' - ' ||
(SUM(total_minutes)/60) || 'h ' || (SUM(total_minutes)%60) || 'm'
FROM usage
WHERE strftime('%Y-%m', usage_date)=strftime('%Y-%m','now','localtime')
GROUP BY app_name
ORDER BY SUM(total_minutes) DESC;
")

[ -z "$MONTHLY_REPORT" ] && MONTHLY_REPORT="No data."

# ---------- Firestick 1080p status ----------
FIRESTICK_1080_ADB_STATE=$(adb devices 2>/dev/null |
    awk '$1 == "192.168.1.13:5555" { print $2; exit }')
[ -n "$FIRESTICK_1080_ADB_STATE" ] || FIRESTICK_1080_ADB_STATE="not connected"
FIRESTICK_1080_STATUS="ADB status: $FIRESTICK_1080_ADB_STATE"

# ---------- Samsung TV power-on time ----------
SAMSUNG_ON_TODAY=$(sqlite3 "$DB_PATH" "
SELECT COALESCE(SUM(total_minutes),0)
FROM device_usage
WHERE device_name='Samsung TV'
  AND usage_date=date('now','localtime');
")
[[ "$SAMSUNG_ON_TODAY" =~ ^[0-9]+$ ]] || SAMSUNG_ON_TODAY=0

format_minutes() {
    local total="$1"
    echo "$((total / 60))h $((total % 60))m"
}

samsung_app_period() {
    local period="$1" date_filter rows app_name minutes app
    local -a app_totals=()
    case "$period" in
        today) date_filter="= date('now','localtime')" ;;
        week) date_filter=">= date('now','localtime','-6 days')" ;;
        month) date_filter=">= date('now','localtime','start of month')" ;;
        *) echo "Invalid Samsung app period: $period" >&2; return 1 ;;
    esac

    rows=$(sqlite3 -separator '|' "$DB_PATH" "
SELECT app_name, SUM(visible)
FROM tv_app_activity_minute
WHERE date(minute_start,'unixepoch','localtime') $date_filter
GROUP BY app_id, app_name
HAVING SUM(visible) > 0
ORDER BY SUM(visible) DESC, app_name;
") || return 1
    if [ -z "$rows" ]; then
        echo "No app activity"
        return
    fi

    while IFS='|' read -r app_name minutes; do
        app_totals+=("$app_name $(format_minutes "$minutes")")
    done <<< "$rows"
    local summary=""
    for app in "${app_totals[@]}"; do
        [ -n "$summary" ] && summary+=" · "
        summary+="$app"
    done
    echo "$summary"
}

SAMSUNG_APP_TODAY=$(samsung_app_period today) || exit 1
SAMSUNG_APP_WEEK=$(samsung_app_period week) || exit 1
SAMSUNG_APP_MONTH=$(samsung_app_period month) || exit 1

# ---------- Separate Device Messages ----------
FIRESTICK_STATUS_NOTE=""
if [ "$FIRESTICK_1080_ADB_STATE" != "device" ]; then
    FIRESTICK_STATUS_NOTE="
⚠️ Monitor: $FIRESTICK_1080_STATUS"
fi

MESSAGE_1080P="📺 Firestick 1080p

📅 Today
$TODAY_REPORT

📆 7 days
$WEEKLY_REPORT

🗓 Month
$MONTHLY_REPORT
$FIRESTICK_STATUS_NOTE"

MESSAGE_SAMSUNG="📺 Samsung TV
TV on today: $(format_minutes "$SAMSUNG_ON_TODAY")

Apps (visible-time estimates)
📅 Today: $SAMSUNG_APP_TODAY
📆 7 days: $SAMSUNG_APP_WEEK
🗓 Month: $SAMSUNG_APP_MONTH"

if [[ "${DRY_RUN:-0}" == "1" ]]; then
   printf '%s\n\n%s\n' "$MESSAGE_1080P" "$MESSAGE_SAMSUNG"
   exit 0
fi

if [ -z "$BOT_TOKEN" ] || [ -z "$CHAT_ID" ]; then
    echo "Telegram BOT_TOKEN or CHAT_ID is missing."
    exit 1
fi

SEND_FAILED=0
for MESSAGE in "$MESSAGE_1080P" "$MESSAGE_SAMSUNG"; do
    if ! curl -fsS -X POST \
        "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
        -d "chat_id=${CHAT_ID}" \
        --data-urlencode "text=${MESSAGE}" \
        -o /dev/null; then
        echo "Failed to send one Telegram usage message."
        SEND_FAILED=1
    fi
done

exit "$SEND_FAILED"

