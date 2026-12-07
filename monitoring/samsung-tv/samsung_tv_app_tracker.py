#!/usr/bin/env python3

import fcntl
import json
import logging
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


BASE_DIR = Path(__file__).resolve().parents[2]
DB_PATH = BASE_DIR / "data/app_usage.db"
APPS_PATH = Path(__file__).resolve().with_name("samsung_tv_apps.json")
TV_IP = "192.168.1.9"
API_URL = f"http://{TV_IP}:8001/api/v2/applications"
LOG_PATH = Path("/tmp/samsung_tv_app_tracker.log")
LOCK_PATH = Path("/tmp/samsung_tv_app_tracker.lock")
RETENTION_DAYS = 90

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def load_apps():
    try:
        apps = json.loads(APPS_PATH.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot load app registry {APPS_PATH}: {exc}") from exc

    if not isinstance(apps, list) or not apps:
        raise ValueError(f"{APPS_PATH} must contain a non-empty JSON list")

    seen_ids = set()
    for app in apps:
        if (
            not isinstance(app, dict)
            or not isinstance(app.get("id"), str)
            or not re.fullmatch(r"[A-Za-z0-9._-]+", app["id"])
            or not isinstance(app.get("name"), str)
            or not app["name"].strip()
        ):
            raise ValueError(f"Invalid app entry in {APPS_PATH}: {app!r}")
        if app["id"] in seen_ids:
            raise ValueError(f"Duplicate app ID in {APPS_PATH}: {app['id']}")
        seen_ids.add(app["id"])
    return apps


def ensure_database(connection):
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS tv_app_poll_minute (
            minute_start INTEGER PRIMARY KEY,
            tv_power TEXT NOT NULL,
            apps_checked INTEGER NOT NULL,
            apps_ok INTEGER NOT NULL,
            discovery_status TEXT NOT NULL DEFAULT 'unknown',
            discovered_count INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS tv_app_catalog (
            app_id TEXT PRIMARY KEY,
            app_name TEXT NOT NULL,
            source TEXT NOT NULL,
            first_seen INTEGER NOT NULL,
            last_seen INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tv_app_activity_minute (
            minute_start INTEGER NOT NULL,
            app_id TEXT NOT NULL,
            app_name TEXT NOT NULL,
            running INTEGER NOT NULL,
            visible INTEGER NOT NULL,
            PRIMARY KEY (minute_start, app_id)
        );

        CREATE INDEX IF NOT EXISTS idx_tv_app_activity_name_minute
            ON tv_app_activity_minute(app_name, minute_start);
        """
    )
    columns = {
        row[1] for row in connection.execute("PRAGMA table_info(tv_app_poll_minute)")
    }
    if "discovery_status" not in columns:
        connection.execute(
            "ALTER TABLE tv_app_poll_minute ADD COLUMN "
            "discovery_status TEXT NOT NULL DEFAULT 'unknown'"
        )
    if "discovered_count" not in columns:
        connection.execute(
            "ALTER TABLE tv_app_poll_minute ADD COLUMN "
            "discovered_count INTEGER NOT NULL DEFAULT 0"
        )
    cutoff = int(time.time()) - RETENTION_DAYS * 86400
    connection.execute(
        "DELETE FROM tv_app_activity_minute WHERE minute_start < ?", (cutoff,)
    )
    connection.execute(
        "DELETE FROM tv_app_poll_minute WHERE minute_start < ?", (cutoff,)
    )


def parse_app_list(payload):
    if isinstance(payload, list):
        entries = payload
    elif isinstance(payload, dict):
        entries = None
        for key in ("applications", "apps", "data", "list"):
            candidate = payload.get(key)
            if isinstance(candidate, list):
                entries = candidate
                break
            if isinstance(candidate, dict):
                nested = parse_app_list(candidate)
                if nested is not None:
                    entries = nested
                    break
        if entries is None and (
            isinstance(payload.get("appId"), str)
            or isinstance(payload.get("id"), str)
        ):
            entries = [payload]
    else:
        return None

    apps = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        app_id = entry.get("appId") or entry.get("id")
        name = entry.get("name") or entry.get("appName")
        if (
            isinstance(app_id, str)
            and re.fullmatch(r"[A-Za-z0-9._-]+", app_id)
            and isinstance(name, str)
            and name.strip()
        ):
            apps.append({"id": app_id, "name": name.strip()})
    return apps


def discover_apps():
    request = Request(API_URL, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=5) as response:
            payload = json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            return "unsupported", []
        logging.warning("App-list discovery request failed: HTTP %s", exc.code)
        return "error", []
    except (OSError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        logging.warning("App-list discovery request failed: %s", exc)
        return "error", []

    apps = parse_app_list(payload)
    if apps is None:
        logging.warning("TV app-list endpoint returned an unrecognized response")
        return "unrecognized", []
    return "available", apps


def merge_apps(configured, discovered, catalog_rows):
    apps_by_id = {app["id"]: dict(app) for app in configured}
    for app_id, app_name in catalog_rows:
        apps_by_id.setdefault(app_id, {"id": app_id, "name": app_name})
    for app in discovered:
        apps_by_id[app["id"]] = dict(app)
    return list(apps_by_id.values())


def get_power_state():
    request = Request(f"http://{TV_IP}:8001/api/v2/", headers={"Accept": "application/json"})
    with urlopen(request, timeout=5) as response:
        payload = json.load(response)
    power = payload.get("device", {}).get("PowerState")
    if not isinstance(power, str):
        raise ValueError("TV API response has no device PowerState")
    power = power.lower()
    if power == "on":
        return "on"
    if power in {"off", "standby", "sleep", "suspend"}:
        return "off"
    raise ValueError(f"Unrecognized TV PowerState: {power}")


def query_app(app):
    request = Request(
        f"{API_URL}/{app['id']}",
        headers={"Accept": "application/json"},
    )
    with urlopen(request, timeout=4) as response:
        result = json.load(response)
    if result.get("id") != app["id"]:
        raise ValueError(f"Unexpected app ID returned for {app['name']}")
    running = result.get("running")
    visible = result.get("visible")
    if not isinstance(running, bool) or not isinstance(visible, bool):
        raise ValueError(f"Invalid running/visible state for {app['name']}")
    return {"running": running, "visible": visible}


def sample_apps(configured_apps, now):
    minute_start = now - now % 60
    discovery_status, discovered_apps = discover_apps()
    with sqlite3.connect(DB_PATH) as connection:
        ensure_database(connection)
        catalog_rows = connection.execute(
            "SELECT app_id, app_name FROM tv_app_catalog"
        ).fetchall()
        apps = merge_apps(configured_apps, discovered_apps, catalog_rows)
        for app in configured_apps:
            connection.execute(
                """
                INSERT INTO tv_app_catalog
                    (app_id, app_name, source, first_seen, last_seen)
                VALUES (?, ?, 'configured', ?, ?)
                ON CONFLICT(app_id) DO UPDATE SET
                    app_name = excluded.app_name,
                    source = 'configured',
                    last_seen = excluded.last_seen
                """,
                (app["id"], app["name"], now, now),
            )
        for app in discovered_apps:
            connection.execute(
                """
                INSERT INTO tv_app_catalog
                    (app_id, app_name, source, first_seen, last_seen)
                VALUES (?, ?, 'discovered', ?, ?)
                ON CONFLICT(app_id) DO UPDATE SET
                    app_name = excluded.app_name,
                    source = CASE
                        WHEN tv_app_catalog.source = 'configured'
                        THEN 'configured' ELSE 'discovered' END,
                    last_seen = excluded.last_seen
                """,
                (app["id"], app["name"], now, now),
            )

    try:
        power_state = get_power_state()
    except (OSError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        logging.warning("Could not read TV power status: %s", exc)
        power_state = "unknown"

    results = []
    if power_state == "on":
        for app in apps:
            try:
                status = query_app(app)
            except (
                OSError,
                HTTPError,
                URLError,
                TimeoutError,
                ValueError,
                json.JSONDecodeError,
            ) as exc:
                logging.warning(
                    "Could not read %s (%s): %s", app["name"], app["id"], exc
                )
                continue
            results.append((app, status))
    else:
        logging.info("TV power is %s; app API polling skipped", power_state)

    with sqlite3.connect(DB_PATH) as connection:
        ensure_database(connection)
        connection.execute(
            """
            INSERT INTO tv_app_poll_minute
                (minute_start, tv_power, apps_checked, apps_ok,
                 discovery_status, discovered_count)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(minute_start) DO UPDATE SET
                tv_power = excluded.tv_power,
                apps_checked = excluded.apps_checked,
                apps_ok = excluded.apps_ok,
                discovery_status = excluded.discovery_status,
                discovered_count = excluded.discovered_count
            """,
            (
                minute_start,
                power_state,
                len(apps),
                len(results),
                discovery_status,
                len(discovered_apps),
            ),
        )
        for app, status in results:
            connection.execute(
                """
                INSERT INTO tv_app_activity_minute
                    (minute_start, app_id, app_name, running, visible)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(minute_start, app_id) DO UPDATE SET
                    app_name = excluded.app_name,
                    running = excluded.running,
                    visible = excluded.visible
                """,
                (
                    minute_start,
                    app["id"],
                    app["name"],
                    int(status["running"]),
                    int(status["visible"]),
                ),
            )

    visible_apps = [
        app["name"] for app, status in results if status["visible"]
    ]
    running_apps = [
        app["name"] for app, status in results if status["running"]
    ]
    logging.info(
        "Discovery=%s (%s new/listed); sampled %s/%s apps; running=%s; visible=%s",
        discovery_status,
        len(discovered_apps),
        len(results),
        len(apps),
        ", ".join(running_apps) or "none",
        ", ".join(visible_apps) or "none",
    )
    print(
        json.dumps(
            {
                "tv_power": power_state,
                "apps_checked": len(apps),
                "apps_ok": len(results),
                "discovery_status": discovery_status,
                "discovered_count": len(discovered_apps),
                "running": running_apps,
                "visible": visible_apps,
            }
        )
    )


def format_minutes(minutes):
    return f"{minutes // 60}h {minutes % 60:02d}m"


def get_periods():
    today = datetime.now().date()
    return [
        ("Today", today.isoformat()),
        ("Last 7 days", (today.fromordinal(today.toordinal() - 6)).isoformat()),
        ("This month", today.replace(day=1).isoformat()),
    ]


def period_report(connection, title, start_date, end_date=None):
    conditions = ["date(minute_start, 'unixepoch', 'localtime') >= ?"]
    params = [start_date]
    if end_date:
        conditions.append("date(minute_start, 'unixepoch', 'localtime') <= ?")
        params.append(end_date)
    rows = connection.execute(
        """
        SELECT app_name,
               SUM(visible) AS visible_minutes,
               SUM(running) AS running_minutes
        FROM tv_app_activity_minute
        WHERE """
        + " AND ".join(conditions)
        + """
        GROUP BY app_id, app_name
        HAVING visible_minutes > 0 OR running_minutes > 0
        ORDER BY visible_minutes DESC, running_minutes DESC, app_name
        """,
        params,
    ).fetchall()
    lines = [f"{title}"]
    if not rows:
        lines.append("  No sampled app activity.")
    else:
        for name, visible_minutes, running_minutes in rows:
            label = f"{name}: {format_minutes(visible_minutes)} visible"
            if running_minutes > visible_minutes:
                label += f" · {format_minutes(running_minutes)} running"
            lines.append(f"  • {label}")
    return lines


def print_stats(period):
    if not DB_PATH.exists():
        print("No Samsung TV app samples yet. The minute tracker must run first.")
        return

    today = datetime.now().date()
    periods = {
        "today": [("Today", today.isoformat(), today.isoformat())],
        "week": [
            (
                "Last 7 days",
                today.fromordinal(today.toordinal() - 6).isoformat(),
                today.isoformat(),
            )
        ],
        "month": [
            ("This month", today.replace(day=1).isoformat(), today.isoformat())
        ],
        "all": [
            (label, start, today.isoformat())
            for label, start in get_periods()
        ],
    }
    if period not in periods:
        raise ValueError("Use: stats [today|week|month|all]")

    with sqlite3.connect(DB_PATH) as connection:
        ensure_database(connection)
        latest = connection.execute(
            """
            SELECT minute_start, tv_power, apps_checked, apps_ok
                   , discovery_status, discovered_count
            FROM tv_app_poll_minute
            ORDER BY minute_start DESC
            LIMIT 1
            """
        ).fetchone()
        print("Samsung TV app usage")
        print(f"Date: {today.strftime('%A, %d %B %Y')}")
        if latest:
            timestamp, power, checked, ok, discovery_status, discovered_count = latest
            states = connection.execute(
                """
                SELECT app_name, running, visible
                FROM tv_app_activity_minute
                WHERE minute_start = ?
                ORDER BY visible DESC, running DESC, app_name
                """,
                (timestamp,),
            ).fetchall()
            running = [name for name, is_running, _ in states if is_running]
            visible = [name for name, _, is_visible in states if is_visible]
            print(f"Latest sample: {datetime.fromtimestamp(timestamp):%H:%M} · TV {power} · {ok}/{checked} app checks")
            if discovery_status == "available":
                print(f"Automatic app discovery: available · {discovered_count} app(s) listed")
            elif discovery_status == "unsupported":
                print("Automatic app discovery: TV app-list endpoint returned 404")
            else:
                print(f"Automatic app discovery: {discovery_status}")
            print(f"Visible now: {', '.join(visible) if visible else 'none confirmed'}")
            print(f"Running now: {', '.join(running) if running else 'none confirmed'}")
        else:
            print("Latest sample: none")
        print()
        for label, start_date, end_date in periods[period]:
            print("\n".join(period_report(connection, label, start_date, end_date)))
            print()
        print("Visible time is estimated from one-minute samples; background-running time is shown separately.")
        if latest and discovery_status == "unsupported":
            print(f"To track another app on this TV, add its ID and name to {APPS_PATH.name}; the TV does not expose its app list.")


def main():
    args = sys.argv[1:]
    if args and args[0] == "stats":
        print_stats(args[1] if len(args) > 1 else "all")
        return
    if args and args[0] in {"-h", "--help", "help"}:
        print(
            "Usage:\n"
            "  samsung_tv_app_tracker.py          Sample configured TV apps\n"
            "  samsung_tv_app_tracker.py stats    Show today, 7-day, and month stats\n"
            "  samsung_tv_app_tracker.py stats today|week|month"
        )
        return
    if args:
        raise ValueError("Unknown arguments. Use --help.")

    apps = load_apps()
    with LOCK_PATH.open("w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logging.info("Another app tracker run is active; skipping this tick")
            return
        sample_apps(apps, int(time.time()))


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        logging.error("Samsung TV app tracker failed: %s", exc, exc_info=True)
        print(f"Samsung TV app tracker error: {exc}", file=sys.stderr)
        sys.exit(1)
