#!/usr/bin/env python3

import json
import logging
import os
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from samsung_tv_notify import send_notification


BASE_DIR = Path(__file__).resolve().parents[2]
DB_PATH = BASE_DIR / "data/app_usage.db"
CONF_PATH = BASE_DIR / "config/telegram.conf"
OVERRIDE_PATH = BASE_DIR / "data/state/youtube_override.txt"
ALERT_PATH = BASE_DIR / "data/state/youtube_samsung_alert_sent.txt"
REMOTE_SCRIPT = Path(__file__).resolve().with_name("samsung_tv_remote.py")
REMOTE_PYTHON = BASE_DIR / "projects/tizenws-test/venv/bin/python"
TV_IP = "192.168.1.9"
REMINDER_STATE_PATH = BASE_DIR / "data/state/samsung_tv_youtube_reminders.json"
REMINDER_MILESTONES = (15, 30, 45, 55)
YOUTUBE_APP_ID = "111299001912"
YOUTUBE_PACKAGE = "com.amazon.firetv.youtube"
LOG_PATH = Path("/tmp/samsung_tv_youtube_restrict.log")

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def get_shared_usage(today):
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as connection:
        row = connection.execute(
            """
            SELECT
                (SELECT COALESCE(SUM(total_minutes), 0)
                 FROM usage
                 WHERE usage_date = ? AND app_name = ?)
              + (SELECT COALESCE(SUM(total_minutes), 0)
                 FROM device_app_usage
                 WHERE usage_date = ? AND app_name = ?
                   AND device_name = 'Firestick 4K')
              + (SELECT COALESCE(SUM(visible), 0)
                 FROM tv_app_activity_minute
                 WHERE app_id = ?
                   AND date(minute_start, 'unixepoch', 'localtime') = ?)
            """,
            (
                today,
                YOUTUBE_PACKAGE,
                today,
                YOUTUBE_PACKAGE,
                YOUTUBE_APP_ID,
                today,
            ),
        ).fetchone()
    return int(row[0])


def get_override(today):
    if not OVERRIDE_PATH.exists():
        return 0
    try:
        override_date, extra = OVERRIDE_PATH.read_text().strip().split("|", 1)
    except (OSError, ValueError):
        logging.warning("Ignoring malformed YouTube allowance override")
        return 0
    if override_date != today or not extra.isdigit():
        return 0
    return int(extra)


def get_youtube_status():
    request = Request(
        f"http://{TV_IP}:8001/api/v2/applications/{YOUTUBE_APP_ID}",
        headers={"Accept": "application/json"},
    )
    with urlopen(request, timeout=5) as response:
        payload = json.load(response)
    if payload.get("id") != YOUTUBE_APP_ID:
        raise ValueError("Samsung TV returned an unexpected app ID")
    if not isinstance(payload.get("visible"), bool):
        raise ValueError("Samsung TV returned an invalid YouTube visibility state")
    return payload["visible"]


def read_reminder_state(today):
    if not REMINDER_STATE_PATH.exists():
        return {"date": today, "sent_milestones": []}
    try:
        state = json.loads(REMINDER_STATE_PATH.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read Samsung YouTube reminder state: {exc}") from exc
    if (
        not isinstance(state, dict)
        or not isinstance(state.get("date"), str)
        or not isinstance(state.get("sent_milestones"), list)
        or any(
            type(milestone) is not int or milestone not in REMINDER_MILESTONES
            for milestone in state["sent_milestones"]
        )
    ):
        raise RuntimeError("Samsung YouTube reminder state has an invalid format")
    if state["date"] != today:
        return {"date": today, "sent_milestones": []}
    return state


def save_reminder_state(state):
    REMINDER_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = REMINDER_STATE_PATH.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(state) + "\n")
    temporary_path.replace(REMINDER_STATE_PATH)


def send_tizen_notification(message):
    send_notification(message)


def send_usage_reminder(today, shared_usage, effective_limit):
    if shared_usage < REMINDER_MILESTONES[0]:
        return None

    state = read_reminder_state(today)
    reached = [
        milestone
        for milestone in REMINDER_MILESTONES
        if shared_usage >= milestone
    ]
    due = [
        milestone
        for milestone in reached
        if milestone not in state["sent_milestones"]
    ]
    if not due:
        return None

    remaining = max(0, effective_limit - shared_usage)
    message = (
        f"Ilan, {shared_usage} minutes used!\n"
        f"{remaining} minutes remaining today."
    )
    send_tizen_notification(message)

    state["sent_milestones"] = sorted(
        set(state["sent_milestones"]) | set(reached)
    )
    save_reminder_state(state)
    return max(due)


def get_credentials():
    result = subprocess.run(
        [
            "/bin/bash",
            "-c",
            'source "$1"; printf "%s\\0%s\\0" "${BOT_TOKEN:-}" "${CHAT_ID:-}"',
            "bash",
            str(CONF_PATH),
        ],
        check=True,
        capture_output=True,
        timeout=5,
    )
    values = result.stdout.split(b"\0")
    if len(values) < 3 or not values[0] or not values[1]:
        raise RuntimeError("Telegram credentials are missing from config")
    return values[0].decode(), values[1].decode()


def send_telegram_alert(message):
    token, chat_id = get_credentials()
    request = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=urlencode({"chat_id": chat_id, "text": message}).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=8) as response:
            payload = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Telegram returned HTTP {exc.code}") from exc
    except URLError as exc:
        raise RuntimeError(f"Telegram request failed: {exc.reason}") from exc
    if payload.get("ok") is not True:
        raise RuntimeError("Telegram rejected the YouTube restriction alert")


def main():
    now = datetime.now()
    today = now.date().isoformat()
    normal_limit = 120 if now.weekday() >= 5 else 60
    cutoff_minutes = 21 * 60 if now.weekday() >= 5 else 20 * 60 + 30
    cutoff_time = "09:00 PM" if now.weekday() >= 5 else "08:30 PM"
    extra_minutes = get_override(today)
    effective_limit = normal_limit + extra_minutes
    shared_usage = get_shared_usage(today)

    try:
        youtube_visible = get_youtube_status()
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        logging.warning("Samsung YouTube status unavailable: %s", exc)
        return

    extension_active = extra_minutes > 0 and shared_usage < effective_limit
    block_reason = ""
    if youtube_visible and not extension_active:
        if shared_usage >= effective_limit:
            block_reason = "daily limit"
        elif now.hour * 60 + now.minute >= cutoff_minutes:
            block_reason = "evening cutoff"

    reminder_milestone = None
    reminder_error = None
    if youtube_visible and not block_reason and os.environ.get("DRY_RUN") != "1":
        try:
            reminder_milestone = send_usage_reminder(
                today, shared_usage, effective_limit
            )
        except (OSError, RuntimeError) as exc:
            logging.error("Samsung YouTube reminder could not be sent: %s", exc)
            reminder_error = str(exc)

    result = {
        "tv_ip": TV_IP,
        "youtube_visible": youtube_visible,
        "shared_usage_minutes": shared_usage,
        "effective_limit_minutes": effective_limit,
        "block_reason": block_reason or None,
        "reminder_milestone": reminder_milestone,
        "reminder_error": reminder_error,
    }
    if not block_reason:
        if os.environ.get("DRY_RUN") == "1":
            print(json.dumps(result))
        return

    if os.environ.get("DRY_RUN") == "1":
        result["action"] = "would send KEY_HOME"
        print(json.dumps(result))
        return

    try:
        remote_result = subprocess.run(
            [str(REMOTE_PYTHON), str(REMOTE_SCRIPT), "home"],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logging.error("Could not send Samsung HOME key: %s", exc)
        raise

    if ALERT_PATH.exists() and ALERT_PATH.read_text().strip() != today:
        ALERT_PATH.unlink()
    if not ALERT_PATH.exists():
        message = (
            f"📺 Samsung TV YouTube {block_reason}\n\n"
            f"Shared YouTube usage: {shared_usage} / {effective_limit} minutes\n"
            f"Evening cutoff: {cutoff_time}\n"
            f"Sent HOME to leave YouTube. Use /unblock 30 to add time today."
        )
        try:
            send_telegram_alert(message)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            logging.error("Samsung restriction alert could not be sent: %s", exc)
            raise
        ALERT_PATH.write_text(today + "\n")

    logging.info(
        "Sent Samsung HOME key for %s; YouTube usage %s/%s; %s",
        block_reason,
        shared_usage,
        effective_limit,
        remote_result.stdout.strip(),
    )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        sqlite3.Error,
        RuntimeError,
        subprocess.SubprocessError,
        ValueError,
    ) as exc:
        logging.error("Samsung YouTube restriction failed: %s", exc, exc_info=True)
        print(f"Samsung YouTube restriction error: {exc}", file=sys.stderr)
        sys.exit(1)
