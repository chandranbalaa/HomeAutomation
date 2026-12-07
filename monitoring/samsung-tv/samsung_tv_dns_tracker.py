#!/usr/bin/env python3

import fcntl
import json
import logging
import sqlite3
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


BASE_DIR = Path(__file__).resolve().parents[2]
DB_PATH = BASE_DIR / "data/app_usage.db"
STATE_PATH = BASE_DIR / "data/state/.samsung_tv_dns_tracker_state"
FTL_DB_PATH = "/etc/pihole/pihole-FTL.db"
TV_IP = "192.168.1.9"
TV_API_URL = f"https://{TV_IP}:8002/api/v2/"
FOREGROUND_PROBE = Path(__file__).resolve().with_name("samsung_tv_foreground_probe.py")
FOREGROUND_PYTHON = BASE_DIR / "projects/tizenws-test/venv/bin/python"
ACTIVE_WINDOW_SECONDS = 300
LOG_PATH = Path("/tmp/samsung_tv_dns_tracker.log")
LOCK_PATH = Path("/tmp/samsung_tv_dns_tracker.lock")

APP_DOMAINS = {
    "YouTube": ("youtube.com", "googlevideo.com", "ytimg.com"),
    "Hotstar": ("hotstar.com", "disneyplus.com"),
    "Prime Video": ("primevideo.com", "amazonvideo.com", "aiv-cdn.net"),
    "Netflix": ("netflix.com", "nflxvideo.net", "nflximg.net", "nflxso.net"),
}

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


FTL_QUERY = r'''
import json
import sqlite3
import sys

_, db_path, client_ip, cutoff, roots_json = sys.argv
roots = json.loads(roots_json)
conditions = []
parameters = [client_ip, int(cutoff)]
for root in roots:
    conditions.extend(("d.domain = ?", "d.domain LIKE ?"))
    parameters.extend((root, "%." + root))

connection = sqlite3.connect("file:" + db_path + "?mode=ro", uri=True, timeout=8)
rows = connection.execute(
    """
    SELECT q.timestamp, d.domain
    FROM query_storage AS q
    JOIN client_by_id AS c ON c.id = q.client
    JOIN domain_by_id AS d ON d.id = q.domain
    WHERE c.ip = ? AND q.timestamp >= ?
      AND (""" + " OR ".join(conditions) + """)
    ORDER BY q.timestamp DESC
    LIMIT 5000
    """,
    parameters,
).fetchall()
print(json.dumps(rows))
'''


def get_power_state():
    request = Request(TV_API_URL, headers={"Accept": "application/json"})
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


def get_recent_app_signals(now):
    roots = sorted({root for domains in APP_DOMAINS.values() for root in domains})
    command = [
        "/usr/bin/sudo",
        "-n",
        "-u",
        "pihole",
        "/usr/bin/python3",
        "-c",
        FTL_QUERY,
        FTL_DB_PATH,
        TV_IP,
        str(now - ACTIVE_WINDOW_SECONDS),
        json.dumps(roots),
    ]
    result = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    rows = json.loads(result.stdout)

    signals = {}
    for timestamp, domain in rows:
        app_name = next(
            (
                app
                for app, domains in APP_DOMAINS.items()
                if any(domain == root or domain.endswith("." + root) for root in domains)
            ),
            None,
        )
        if app_name is None:
            continue

        signal = signals.setdefault(
            app_name,
            {"last_seen": timestamp, "domain": domain, "query_count": 0},
        )
        signal["query_count"] += 1
        if timestamp > signal["last_seen"]:
            signal["last_seen"] = timestamp
            signal["domain"] = domain

    return signals


def get_foreground_app():
    result = subprocess.run(
        [str(FOREGROUND_PYTHON), str(FOREGROUND_PROBE)],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    payload = json.loads(result.stdout)
    if not isinstance(payload, dict) or not isinstance(payload.get("connected"), bool):
        raise ValueError("Foreground probe returned an invalid response")

    app_id = payload.get("app_id")
    app_name = payload.get("app_name")
    if app_id is not None and (not isinstance(app_id, str) or not isinstance(app_name, str)):
        raise ValueError("Foreground probe returned invalid app details")

    if app_id:
        status = "visible"
    elif payload["connected"]:
        status = "not_confirmed"
    else:
        status = "unavailable"

    return {
        "status": status,
        "app_id": app_id,
        "app_name": app_name,
    }


def ensure_database():
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tv_dns_activity_minute (
                minute_start INTEGER PRIMARY KEY,
                app_name TEXT,
                signal_domain TEXT,
                signal_timestamp INTEGER,
                tv_power TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tv_foreground_activity_minute (
                minute_start INTEGER PRIMARY KEY,
                app_name TEXT,
                app_id TEXT,
                probe_status TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "DELETE FROM tv_dns_activity_minute WHERE minute_start < ?",
            (int(time.time()) - 90 * 86400,),
        )
        connection.execute(
            "DELETE FROM tv_foreground_activity_minute WHERE minute_start < ?",
            (int(time.time()) - 90 * 86400,),
        )


def get_previous_status():
    if not STATE_PATH.exists():
        return None

    try:
        state = json.loads(STATE_PATH.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read tracker state at {STATE_PATH}") from exc

    status = state.get("status")
    if not isinstance(status, str):
        raise ValueError(f"Invalid tracker state in {STATE_PATH}")
    return status


def save_status(status, timestamp):
    temporary_path = STATE_PATH.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps({"status": status, "last_ts": timestamp}) + "\n"
    )
    temporary_path.replace(STATE_PATH)


def record_sample(minute_start, power_state, app_name, signal, foreground):
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO tv_dns_activity_minute
                (minute_start, app_name, signal_domain, signal_timestamp, tv_power)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(minute_start) DO UPDATE SET
                app_name = excluded.app_name,
                signal_domain = excluded.signal_domain,
                signal_timestamp = excluded.signal_timestamp,
                tv_power = excluded.tv_power
            """,
            (
                minute_start,
                app_name,
                signal["domain"] if signal else None,
                signal["last_seen"] if signal else None,
                power_state,
            ),
        )
        connection.execute(
            """
            INSERT INTO tv_foreground_activity_minute
                (minute_start, app_name, app_id, probe_status)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(minute_start) DO UPDATE SET
                app_name = excluded.app_name,
                app_id = excluded.app_id,
                probe_status = excluded.probe_status
            """,
            (
                minute_start,
                foreground["app_name"],
                foreground["app_id"],
                foreground["status"],
            ),
        )


def main():
    with LOCK_PATH.open("w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logging.info("Previous monitoring run is still active; skipping this tick")
            return

        ensure_database()
        now = int(time.time())
        minute_start = now - now % 60

        try:
            power_state = get_power_state()
        except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
            logging.warning("TV status unavailable; app activity not estimated: %s", exc)
            power_state = "unknown"

        signals = get_recent_app_signals(now) if power_state == "on" else {}
        app_name, signal = (
            max(signals.items(), key=lambda item: item[1]["last_seen"])
            if signals
            else (None, None)
        )

        if power_state == "off":
            foreground = {
                "status": "not_probed",
                "app_id": None,
                "app_name": None,
            }
        else:
            try:
                foreground = get_foreground_app()
            except (
                json.JSONDecodeError,
                subprocess.SubprocessError,
                ValueError,
            ) as exc:
                logging.warning("Foreground app probe failed: %s", exc)
                foreground = {
                    "status": "error",
                    "app_id": None,
                    "app_name": None,
                }

        status = (
            f"power:{power_state}|dns:{app_name or 'none'}|"
            f"foreground:{foreground['app_id'] or foreground['status']}"
        )
        record_sample(minute_start, power_state, app_name, signal, foreground)

        previous_status = get_previous_status()
        if status != previous_status:
            save_status(status, now)
            logging.info("Sampled status changed (Telegram notifications disabled): %s", status)


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        ValueError,
        RuntimeError,
    ) as exc:
        logging.error("Samsung TV DNS tracker failed: %s", exc, exc_info=True)
        sys.exit(1)
