#!/usr/bin/env python3

import json
import logging
import sqlite3
import ssl
import time
from datetime import datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


BASE_DIR = Path(__file__).resolve().parents[2]
DB_PATH = BASE_DIR / "data/app_usage.db"
STATE_PATH = BASE_DIR / "data/state/.samsung_tv_tracker_state"
TV_IP = "192.168.1.9"
DEVICE_NAME = "Samsung TV"
API_URL = f"https://{TV_IP}:8002/api/v2/"
MAX_GAP_SECONDS = 180
LOG_PATH = Path("/tmp/samsung_tv_tracker.log")

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def get_power_state():
    request = Request(API_URL, headers={"Accept": "application/json"})
    context = ssl._create_unverified_context()
    with urlopen(request, timeout=5, context=context) as response:
        payload = json.load(response)

    device = payload.get("device")
    if not isinstance(device, dict):
        raise ValueError("TV API response has no device status")

    power_state = device.get("PowerState")
    if not isinstance(power_state, str):
        raise ValueError("TV API response has no PowerState")

    power_state = power_state.lower()
    if power_state == "on":
        return "on"
    if power_state in {"off", "standby", "sleep", "suspend"}:
        return "off"
    raise ValueError(f"Unrecognized TV PowerState: {power_state}")


def load_state(now):
    if not STATE_PATH.exists():
        return "unknown", now

    try:
        state = json.loads(STATE_PATH.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read tracker state at {STATE_PATH}") from exc

    last_state = state.get("state")
    last_ts = state.get("last_ts")
    if last_state not in {"on", "off", "unknown"}:
        raise ValueError(f"Invalid tracker state in {STATE_PATH}")
    if not isinstance(last_ts, int) or last_ts < 0:
        raise ValueError(f"Invalid tracker timestamp in {STATE_PATH}")
    return last_state, last_ts


def save_state(state, timestamp):
    temporary_path = STATE_PATH.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps({"state": state, "last_ts": timestamp}) + "\n"
    )
    temporary_path.replace(STATE_PATH)


def record_minutes(start_ts, elapsed_seconds):
    elapsed_seconds = max(0, elapsed_seconds)
    if elapsed_seconds > MAX_GAP_SECONDS:
        logging.warning(
            "Long polling gap (%s seconds); capping credited time at %s seconds",
            elapsed_seconds,
            MAX_GAP_SECONDS,
        )
        elapsed_seconds = MAX_GAP_SECONDS
        long_gap = True
    else:
        long_gap = False

    elapsed_minutes = elapsed_seconds // 60
    if elapsed_minutes:
        usage_date = datetime.fromtimestamp(start_ts).date().isoformat()
        with sqlite3.connect(DB_PATH) as connection:
            connection.execute(
                """
                INSERT INTO device_usage (device_name, usage_date, total_minutes)
                VALUES (?, ?, ?)
                ON CONFLICT(device_name, usage_date)
                DO UPDATE SET total_minutes = total_minutes + excluded.total_minutes
                """,
                (DEVICE_NAME, usage_date, elapsed_minutes),
            )
        logging.info("Added %s minute(s) of TV-on time", elapsed_minutes)

    return elapsed_minutes, long_gap


def ensure_database():
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS device_usage (
                device_name TEXT NOT NULL,
                usage_date TEXT NOT NULL,
                total_minutes INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (device_name, usage_date)
            )
            """
        )
        connection.execute(
            "DELETE FROM device_usage WHERE usage_date < date('now', '-90 days')"
        )


def main():
    ensure_database()
    now = int(time.time())
    last_state, last_ts = load_state(now)

    try:
        power_state = get_power_state()
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        logging.warning("TV status unavailable; marking interval unknown: %s", exc)
        save_state("unknown", now)
        return

    next_ts = now
    if last_state == "on":
        elapsed_minutes, long_gap = record_minutes(last_ts, now - last_ts)
        if power_state == "on" and not long_gap:
            next_ts = last_ts + elapsed_minutes * 60

    if power_state != last_state:
        logging.info("TV power state changed: %s -> %s", last_state, power_state)
    save_state(power_state, next_ts)


if __name__ == "__main__":
    main()
