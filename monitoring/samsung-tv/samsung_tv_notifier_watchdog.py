#!/usr/bin/env python3

import fcntl
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from samsung_tv_notify import TV_IP, get_tv_power_state


BASE_DIR = Path(__file__).resolve().parents[2]
HEALTH_URL = f"http://{TV_IP}:9123/health"
LAUNCH_URL = f"http://{TV_IP}:8001/api/v2/applications/TizNotify1.notifier"
STATE_PATH = BASE_DIR / "data/state/samsung_tv_notifier_watchdog.json"
LOCK_PATH = Path("/tmp/samsung_tv_notifier_watchdog.lock")
LOG_PATH = Path("/tmp/samsung_tv_notifier_watchdog.log")
REQUEST_TIMEOUT_SECONDS = 5
LAUNCH_COOLDOWN_SECONDS = 300
VERIFY_ATTEMPTS = 5
VERIFY_INTERVAL_SECONDS = 2
DEFAULT_STATE = {
    "unhealthy_since": None,
    "last_launch_attempt": None,
    "blocked_condition": None,
}

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def timestamp(value):
    return datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")


def read_state():
    if not STATE_PATH.exists():
        return dict(DEFAULT_STATE)
    try:
        state = json.loads(STATE_PATH.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read notifier watchdog state: {exc}") from exc

    if (
        not isinstance(state, dict)
        or set(state) != set(DEFAULT_STATE)
        or any(
            state[key] is not None
            and (type(state[key]) is not int or state[key] < 0)
            for key in ("unhealthy_since", "last_launch_attempt")
        )
        or state["blocked_condition"]
        not in (None, "tv_off", "tv_power_unavailable")
    ):
        raise RuntimeError("Notifier watchdog state has an invalid format")
    return state


def save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = STATE_PATH.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(state) + "\n")
    temporary_path.replace(STATE_PATH)


def check_health():
    request = Request(HEALTH_URL, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            result = json.load(response)
    except HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (OSError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        return False, str(exc)

    if not isinstance(result, dict) or result.get("ok") is not True:
        return False, "invalid health response"
    return True, None


def launch_notifier():
    request = Request(LAUNCH_URL, method="POST")
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Samsung app-launch API returned HTTP {exc.code}") from exc
    except (OSError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Samsung app-launch request failed: {exc}") from exc
    if result is not True:
        raise RuntimeError("Samsung app-launch API did not confirm the launch")


def verify_recovery():
    last_error = "no health response"
    for attempt in range(VERIFY_ATTEMPTS):
        healthy, last_error = check_health()
        if healthy:
            return True, None
        if attempt + 1 < VERIFY_ATTEMPTS:
            time.sleep(VERIFY_INTERVAL_SECONDS)
    return False, last_error


def log_blocked_condition(state, condition, message):
    if state["blocked_condition"] != condition:
        logging.warning("%s", message)
    state["blocked_condition"] = condition


def run_once(now=None):
    now = int(time.time()) if now is None else int(now)
    state = read_state()
    healthy, health_error = check_health()
    if healthy:
        state_changed = False
        if state["unhealthy_since"] is not None:
            logging.info(
                "Notifier recovered at %s",
                timestamp(now),
            )
            state["unhealthy_since"] = None
            state["blocked_condition"] = None
            state_changed = True
        last_attempt = state["last_launch_attempt"]
        if (
            last_attempt is not None
            and now >= last_attempt
            and now - last_attempt >= LAUNCH_COOLDOWN_SECONDS
        ):
            state["last_launch_attempt"] = None
            state_changed = True
        if state_changed:
            save_state(state)
        return "healthy"

    if state["unhealthy_since"] is None:
        state["unhealthy_since"] = now
        logging.error(
            "Notifier health check failed at %s: %s",
            timestamp(now),
            health_error,
        )

    try:
        power_state = get_tv_power_state()
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        log_blocked_condition(
            state,
            "tv_power_unavailable",
            f"TV power status unavailable at {timestamp(now)}; skipping notifier launch: {exc}",
        )
        save_state(state)
        return "tv_power_unavailable"

    if power_state == "off":
        log_blocked_condition(
            state,
            "tv_off",
            f"TV is off at {timestamp(now)}; skipping notifier launch",
        )
        save_state(state)
        return "tv_off"

    if power_state != "on":
        log_blocked_condition(
            state,
            "tv_power_unavailable",
            f"TV power state is unknown at {timestamp(now)}; skipping notifier launch",
        )
        save_state(state)
        return "tv_power_unavailable"

    state["blocked_condition"] = None
    last_attempt = state["last_launch_attempt"]
    if last_attempt is not None and now - last_attempt < LAUNCH_COOLDOWN_SECONDS:
        save_state(state)
        return "cooldown"

    state["last_launch_attempt"] = now
    save_state(state)
    logging.warning("Launching Tizen Notificator at %s", timestamp(now))
    try:
        launch_notifier()
    except (OSError, RuntimeError) as exc:
        logging.error("Tizen Notificator launch failed at %s: %s", timestamp(now), exc)
        return "launch_failed"

    recovered, verify_error = verify_recovery()
    if recovered:
        logging.info(
            "Tizen Notificator recovered at %s after launch",
            timestamp(time.time()),
        )
        state["unhealthy_since"] = None
        state["blocked_condition"] = None
        save_state(state)
        return "recovered"

    logging.error(
        "Tizen Notificator did not recover after launch at %s: %s",
        timestamp(now),
        verify_error,
    )
    return "not_recovered"


def main():
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_PATH.open("a") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        try:
            run_once()
        except (OSError, RuntimeError, ValueError) as exc:
            logging.exception("Samsung notifier watchdog failed: %s", exc)
            print(f"Samsung notifier watchdog failed: {exc}")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
