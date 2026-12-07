#!/bin/bash

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BASE_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
CONF="$BASE_DIR/config/telegram.conf"
DB_PATH="$BASE_DIR/data/app_usage.db"
STATE_DIR="$BASE_DIR/data/state"
OVERRIDE_FILE="$STATE_DIR/youtube_override.txt"
ALERT_FILE="$STATE_DIR/youtube_alert_sent.txt"
ALERT_FILE_4K="$STATE_DIR/youtube_4k_alert_sent.txt"
ALERT_FILE_SAMSUNG="$STATE_DIR/youtube_samsung_alert_sent.txt"
FINAL_WARNING_FILE="$STATE_DIR/youtube_final_warning_sent.txt"
OFFSET_FILE="$STATE_DIR/telegram_offset.txt"
LOG="/tmp/telegram_control.log"
LOCK="/tmp/telegram_control.lock"

exec 9>"$LOCK"
flock -n 9 || exit 0

source "$CONF"

API="https://api.telegram.org/bot${BOT_TOKEN}"
YOUTUBE_PACKAGE="com.amazon.firetv.youtube"
COMMANDS_VERSION="2"
COMMANDS_VERSION_FILE="$STATE_DIR/telegram_commands_version.txt"
COMMANDS_ATTEMPT_FILE="$STATE_DIR/telegram_commands_last_attempt.txt"

log() {
    echo "$(date '+%F %T') - $1" >> "$LOG"
}

sync_telegram_commands() {
    local last_attempt now commands response

    [ "$(cat "$COMMANDS_VERSION_FILE" 2>/dev/null)" = "$COMMANDS_VERSION" ] && return 0

    now=$(date +%s)
    last_attempt=$(cat "$COMMANDS_ATTEMPT_FILE" 2>/dev/null)
    if [[ "$last_attempt" =~ ^[0-9]+$ ]] && (( now - last_attempt < 300 )); then
        return 0
    fi
    printf '%s\n' "$now" > "$COMMANDS_ATTEMPT_FILE"

    commands=$(jq -cn '[
        {"command":"start","description":"Start the TV usage and control bot"},
        {"command":"help","description":"Show available commands"},
        {"command":"stats","description":"Today’s app usage and YouTube limit"},
        {"command":"status","description":"Show YouTube limit and restriction status"},
        {"command":"message","description":"Display a message on the Fire TV"},
        {"command":"unblock","description":"Add minutes to today’s shared YouTube allowance"}
    ]') || {
        log "Could not build Telegram command menu"
        return 1
    }

    response=$(curl -sS --max-time 15 -X POST "${API}/setMyCommands" \
        --data-urlencode "commands=$commands" \
        --data-urlencode 'scope={"type":"all_private_chats"}' \
        2>&1)
    if ! echo "$response" | jq -e '.ok == true' >/dev/null 2>&1; then
        log "Telegram setMyCommands failed: $(echo "$response" | jq -c '{ok,description}' 2>/dev/null || echo 'Request failed')"
        return 1
    fi

    printf '%s\n' "$COMMANDS_VERSION" > "$COMMANDS_VERSION_FILE"
    log "Telegram command menu synchronized"
}

sync_telegram_commands || true

send_message() {
    local chat="$1"
    local message="$2"
    local response

    response=$(curl -sS --max-time 20 -X POST "${API}/sendMessage" \
        -d "chat_id=$chat" \
        --data-urlencode "text=$message" 2>&1)

    if ! echo "$response" | jq -e '.ok == true' >/dev/null 2>&1; then
        log "Telegram sendMessage failed: $(echo "$response" | jq -c '{ok,description}' 2>/dev/null || echo 'Request failed')"
        return 1
    fi
    return 0
}

get_usage() {
    local today
    today=$(date +%F)

    sqlite3 "$DB_PATH" "
        CREATE TABLE IF NOT EXISTS device_app_usage (
            device_name TEXT NOT NULL,
            app_name TEXT NOT NULL,
            usage_date TEXT NOT NULL,
            total_minutes INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_name, app_name, usage_date)
        );
    " >/dev/null

    sqlite3 "$DB_PATH" "
        SELECT
            (SELECT COALESCE(SUM(total_minutes),0)
             FROM usage
             WHERE usage_date='$today' AND app_name='$YOUTUBE_PACKAGE')
            +
            (SELECT COALESCE(SUM(total_minutes),0)
             FROM device_app_usage
             WHERE device_name='Firestick 4K'
               AND usage_date='$today'
               AND app_name='$YOUTUBE_PACKAGE')
            +
            (SELECT COALESCE(SUM(visible),0)
             FROM tv_app_activity_minute
             WHERE app_id='111299001912'
               AND date(minute_start,'unixepoch','localtime')='$today');
    " 2>/dev/null | grep -E '^[0-9]+$' | head -1
}

get_4k_status() {
    local status
    status=$(adb devices 2>/dev/null |
        awk '$1 == "192.168.1.14:5555" { print $2; exit }')
    printf '%s\n' "${status:-not connected}"
}

format_app_time() {
    local minutes="$1"
    if [ "$minutes" -ge 60 ]; then
        printf '%dh %dm' "$((minutes / 60))" "$((minutes % 60))"
    else
        printf '%dm' "$minutes"
    fi
}

get_1080p_app_rows() {
    sqlite3 -separator '|' "$DB_PATH" "
        SELECT CASE app_name
            WHEN 'com.amazon.firetv.youtube' THEN 'YouTube'
            WHEN 'in.startv.hotstar' THEN 'Hotstar'
            WHEN 'org.jellyfin.androidtv' THEN 'Jellyfin'
            WHEN 'studio.scillarium.ottnavigator' THEN 'OTT Navigator'
            WHEN 'com.termux' THEN 'Termux'
            WHEN 'com.sportzx.live' THEN 'SportZX'
            WHEN 'com.doktorigi.slate' THEN 'Slate'
            ELSE app_name
        END, SUM(total_minutes)
        FROM usage
        WHERE usage_date=date('now','localtime')
        GROUP BY app_name
        HAVING SUM(total_minutes) > 0
        ORDER BY SUM(total_minutes) DESC, app_name;
    "
}

get_samsung_app_rows() {
    sqlite3 -separator '|' "$DB_PATH" "
        SELECT c.app_name, COALESCE(SUM(a.visible),0)
        FROM tv_app_catalog AS c
        LEFT JOIN tv_app_activity_minute AS a
          ON a.app_id=c.app_id
         AND date(a.minute_start,'unixepoch','localtime')=date('now','localtime')
        GROUP BY c.app_id, c.app_name
        ORDER BY SUM(a.visible) DESC, c.app_name;
    "
}

format_app_rows() {
    local rows="$1" app_name minutes output=""
    [ -n "$rows" ] || {
        printf 'No app usage recorded today.'
        return 0
    }

    while IFS='|' read -r app_name minutes; do
        [[ "$minutes" =~ ^[0-9]+$ ]] || return 1
        [ -n "$output" ] && output+=$'\n'
        output+="• ${app_name} · $(format_app_time "$minutes")"
    done <<< "$rows"
    printf '%s' "$output"
}

get_limits() {
    if [ "$(date +%u)" -ge 6 ]; then
        LIMIT_MINUTES=120
        CUTOFF_TIME="09:00 PM"
        CUTOFF_MINUTES=1260
    else
        LIMIT_MINUTES=60
        CUTOFF_TIME="08:30 PM"
        CUTOFF_MINUTES=1230
    fi
}

get_override() {
    local today total
    today=$(date +%F)

    EXTRA_MINUTES=0
    EXTENSION_ACTIVE=0
    EFFECTIVE_LIMIT=$LIMIT_MINUTES

    if [ -f "$OVERRIDE_FILE" ]; then
        IFS='|' read -r OVERRIDE_DATE OVERRIDE_MINUTES < "$OVERRIDE_FILE"

        if [ "$OVERRIDE_DATE" = "$today" ] &&
           [[ "$OVERRIDE_MINUTES" =~ ^[0-9]+$ ]]; then
            EXTRA_MINUTES=$OVERRIDE_MINUTES
        else
            rm -f "$OVERRIDE_FILE"
            log "Old or invalid daily extension removed"
        fi
    fi

    EFFECTIVE_LIMIT=$((LIMIT_MINUTES + EXTRA_MINUTES))
    total=$(get_usage)
    total=${total:-0}

    if [ "$EXTRA_MINUTES" -gt 0 ] &&
       [ "$total" -lt "$EFFECTIVE_LIMIT" ]; then
        EXTENSION_ACTIVE=1
    fi
}

stats_message() {
    get_limits
    get_override

    local total remaining state firestick_4k_status
    local app_rows_1080 app_rows_samsung app_usage_1080 app_usage_samsung
    total=$(get_usage)
    total=${total:-0}
    firestick_4k_status=$(get_4k_status)
    if app_rows_1080=$(get_1080p_app_rows); then
        if ! app_usage_1080=$(format_app_rows "$app_rows_1080"); then
            app_usage_1080="Unavailable"
            log "Invalid Firestick 1080p app usage rows"
        fi
    else
        app_usage_1080="Unavailable"
        log "Could not read Firestick 1080p app usage"
    fi
    if app_rows_samsung=$(get_samsung_app_rows); then
        if ! app_usage_samsung=$(format_app_rows "$app_rows_samsung"); then
            app_usage_samsung="Unavailable"
            log "Invalid Samsung app usage rows"
        fi
    else
        app_usage_samsung="Unavailable"
        log "Could not read Samsung app usage"
    fi
    remaining=$((EFFECTIVE_LIMIT - total))
    [ "$remaining" -lt 0 ] && remaining=0

    if [ "$EXTENSION_ACTIVE" -eq 1 ]; then
        state="🔓 Extra time active · cutoff bypassed"
    elif [ "$(date +%H%M)" -ge "$CUTOFF_MINUTES" ]; then
        state="⛔ Blocked · evening cutoff ($CUTOFF_TIME)"
    elif [ "$total" -ge "$EFFECTIVE_LIMIT" ]; then
        state="⛔ Blocked · daily limit reached"
    else
        state="✅ Available"
    fi

    printf '📊 App usage · %s\n\n' "$(date '+%a, %d %b')"
    printf '🔥 Firestick 1080p\n%s\n\n' "$app_usage_1080"
    printf '📺 Samsung TV · visible estimates\n%s\n\n' "$app_usage_samsung"
    if [ "$firestick_4k_status" != "device" ]; then
        printf 'YouTube limit: %s/%sm · up to %sm left\n' "$total" "$EFFECTIVE_LIMIT" "$remaining"
        printf '⚠️ Shared YouTube use may be incomplete (Firestick 4K unavailable).\n'
    else
        printf 'YouTube limit: %s/%sm · %sm left\n' "$total" "$EFFECTIVE_LIMIT" "$remaining"
    fi
    printf '\n%s\n' "$state"
}

help_message() {
    cat <<'HELP'
🏠 HOME CONTROL BOT

Available commands:

/start
Welcome message.

/help
Show this command guide.

/stats
Today's YouTube usage per TV and the shared allowance.

/status
Current YouTube restriction and unlock status.

/message Dinner is ready!
Display an announcement on the Fire TV for 10 seconds.

/unblock 30
Add 30 minutes to today's shared YouTube allowance for both TVs.

The extra allowance bypasses the evening cutoff
while it remains. The Firesticks are force-stopped and the Samsung TV returns to Home
when the shared limit is reached.

You can add 1–1440 extra minutes.
The extension resets automatically at midnight.
Each new command adds minutes to today's existing effective limit.

You can also use: Unblock 30
HELP
}

send_slate_message() {
    local message="$1"
    local output

    # Keep the announcement to one line and at most 240 characters.
    message=$(printf '%s' "$message" | tr '\r\n' '  ')
    message=$(printf '%s' "$message" | sed 's/[[:space:]]*$//')
    message="${message:0:240}"

    if [ -z "$message" ]; then
        echo "⚠️ Please include announcement text."
        return 1
    fi

    if ! command -v adb >/dev/null 2>&1; then
        log "ADB command not found"
        echo "❌ ADB is not installed on the controller."
        return 1
    fi

    # Quote the message for the remote Android shell so spaces and apostrophes survive.
    printf -v quoted_message "'%s'" "$(printf '%s' "$message" | sed "s/'/'\\\\''/g")"

    remote_command="am broadcast -n com.doktorigi.slate/.NoticeReceiver -a com.doktorigi.slate.BROADCAST_MESSAGE --es title 'ANNOUNCEMENT' --es message $quoted_message"

    output=$(timeout 15 adb -s 192.168.1.13:5555 shell "$remote_command" 2>&1)
    local result=$?

    if [ "$result" -eq 0 ] && echo "$output" | grep -q "Broadcast completed"; then
        log "Slate announcement sent to Fire TV"
        echo "📢 Announcement sent to your Fire TV. It will disappear after 10 seconds."
        return 0
    fi

    log "Slate announcement failed (exit $result): $(echo "$output" | tr '\n' ' ' | cut -c1-300)"
    echo "❌ Could not send the announcement to the Fire TV. Check its ADB connection and Slate installation."
    return 1
}

process_message() {
    local chat="$1"
    local text="$2"
    local message=""
    local minutes

    # Only the configured owner chat can control the system.
    if [ "$chat" != "$CHAT_ID" ]; then
        send_message "$chat" "⛔ This bot is private and you are not authorized."
        return
    fi

    # Remove an optional @BotUsername suffix from commands.
    text=$(printf '%s' "$text" | sed -E 's/@[A-Za-z0-9_]+([[:space:]]|$)/\1/')
    text=$(printf '%s' "$text" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
    local lower
    lower=$(printf '%s' "$text" | tr '[:upper:]' '[:lower:]')

    case "$lower" in
        /start|start)
            message="👋 Welcome to HomeLandUpdates!

Your Fire TV YouTube usage controller is online.

$(help_message)"
            ;;

        /help|help)
            message=$(help_message)
            ;;

        /stats|stats|/status|status)
            message=$(stats_message)
            ;;

        /message\ *|message\ *)
            local announcement="${text#* }"
            if [ "$announcement" = "$text" ] || [ -z "$announcement" ]; then
                message="⚠️ Include text after /message.

Example: /message Dinner is ready!"
            else
                message=$(send_slate_message "$announcement")
            fi
            ;;

        /unblock\ *|unblock\ *)
            if [[ "$lower" =~ ^/?unblock[[:space:]]+([0-9]+)$ ]]; then
                minutes="${BASH_REMATCH[1]}"

                if [ "$minutes" -lt 1 ] || [ "$minutes" -gt 1440 ]; then
                    message="⚠️ Invalid extra allowance.

Please choose between 1 and 1440 minutes.

Example: /unblock 30"
                else
                    get_limits

                    local total hours mins remaining effective_limit today existing_extra new_extra base_limit
                    total=$(get_usage)
                    total=${total:-0}
                    today=$(date +%F)

                    # Add the requested minutes to the current effective limit.
                    # If that limit is already exhausted, start from current usage.
                    existing_extra=0
                    if [ -f "$OVERRIDE_FILE" ]; then
                        IFS='|' read -r old_date old_minutes < "$OVERRIDE_FILE"
                        if [ "$old_date" = "$today" ] &&
                           [[ "$old_minutes" =~ ^[0-9]+$ ]]; then
                            existing_extra=$old_minutes
                        fi
                    fi

                    base_limit=$((LIMIT_MINUTES + existing_extra))
                    [ "$base_limit" -lt "$total" ] && base_limit=$total

                    effective_limit=$((base_limit + minutes))
                    new_extra=$((effective_limit - LIMIT_MINUTES))
                    remaining=$((effective_limit - total))
                    [ "$remaining" -lt 0 ] && remaining=0

                    printf '%s|%s\n' "$today" "$new_extra" > "$OVERRIDE_FILE"

                    rm -f "$ALERT_FILE" "$ALERT_FILE_4K" \
                        "$ALERT_FILE_SAMSUNG" "$FINAL_WARNING_FILE"

                    hours=$((total / 60))
                    mins=$((total % 60))

                    if [ "$remaining" -gt 0 ]; then
                        message="🔓 YOUTUBE DAILY LIMIT EXTENDED

Today's usage: ${hours}h ${mins}m (${total} minutes)

Normal daily limit: ${LIMIT_MINUTES} minutes
Extra allowance: +${minutes} minutes

Today's effective limit: ${effective_limit} minutes
Remaining today: ${remaining} minutes

Evening cutoff is bypassed while the extra allowance remains.
YouTube will be blocked when usage reaches ${effective_limit} minutes.

This extension resets automatically at midnight."
                    else
                        message="⚠️ DAILY LIMIT EXTENDED, BUT ALREADY EXHAUSTED

Today's usage: ${total} minutes
New effective limit: ${effective_limit} minutes
Remaining today: 0 minutes

YouTube remains blocked because today's extended allowance is already exhausted."
                    fi

                    log "Daily YouTube allowance extended by ${minutes} minutes; effective limit ${effective_limit}"
                fi
            else
                message="⚠️ Invalid command. Use /unblock 30.
Extra allowance must be between 1 and 1440 minutes."
            fi
            ;;

        *)
            message="❓ Unrecognized command.

Use /help to see available commands.

Example: /unblock 15"
            ;;
    esac

    send_message "$chat" "$message"
}

OFFSET=$(cat "$OFFSET_FILE" 2>/dev/null)
[[ "$OFFSET" =~ ^[0-9]+$ ]] || OFFSET=0

RESPONSE=$(curl -fsS --max-time 40 \
    "${API}/getUpdates?offset=${OFFSET}&limit=20&timeout=25" 2>/dev/null) || {
    log "Telegram getUpdates failed"
    exit 0
}

if ! echo "$RESPONSE" | jq -e '.ok == true' >/dev/null 2>&1; then
    log "Telegram returned an invalid update response"
    exit 0
fi

while IFS= read -r update; do
    [ -z "$update" ] && continue

    update_id=$(echo "$update" | jq -r '.update_id')
    chat=$(echo "$update" | jq -r '.message.chat.id // empty')
    text=$(echo "$update" | jq -r '.message.text // empty')

    if [ -n "$chat" ] && [ -n "$text" ]; then
        process_message "$chat" "$text"
    fi

    # Advance past every processed update, including non-text updates.
    echo $((update_id + 1)) > "$OFFSET_FILE"

done < <(echo "$RESPONSE" | jq -c '.result[]')

