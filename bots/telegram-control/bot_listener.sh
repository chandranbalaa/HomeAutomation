#!/bin/bash

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BASE_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
CONF="$BASE_DIR/config/telegram.conf"
DB="$BASE_DIR/data/app_usage.db"
OFFSET_FILE="$BASE_DIR/data/state/.bot_offset"

source "$CONF"

# Get last offset
if [ -f "$OFFSET_FILE" ]; then
    OFFSET=$(cat "$OFFSET_FILE")
else
    OFFSET=0
fi

# Fetch updates
RESPONSE=$(curl -s "https://api.telegram.org/bot${BOT_TOKEN}/getUpdates?offset=$OFFSET")

UPDATE_ID=$(echo "$RESPONSE" | jq '.result[0].update_id')
CHAT_ID=$(echo "$RESPONSE" | jq '.result[0].message.chat.id')
TEXT=$(echo "$RESPONSE" | jq -r '.result[0].message.text')

# No new message
if [ "$UPDATE_ID" = "null" ]; then
    exit 0
fi

# Save next offset
echo $((UPDATE_ID + 1)) > "$OFFSET_FILE"

# If command is /stats
if [ "$TEXT" = "/stats" ]; then

    REPORT=$(sqlite3 "$DB" "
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

    [ -z "$REPORT" ] && REPORT="No usage today."

    TV_MINUTES=$(sqlite3 "$DB" "
    SELECT COALESCE(SUM(total_minutes),0)
    FROM device_usage
    WHERE device_name='Samsung TV'
      AND usage_date=date('now','localtime');
    ")

    curl -s -X POST "https://api.telegram.org/bot${BOT_TOKEN}/sendMessage" \
         -d chat_id="$CHAT_ID" \
         -d text="📊 Today's Usage

$REPORT

📺 Samsung TV On Time: $((TV_MINUTES / 60))h $((TV_MINUTES % 60))m" > /dev/null
fi

