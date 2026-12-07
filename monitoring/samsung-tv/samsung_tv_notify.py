#!/usr/bin/env python3

import errno
import json
import sqlite3
import sys
import time
import unicodedata
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


TV_IP = "192.168.1.9"
POWER_URL = f"http://{TV_IP}:8001/api/v2/"
NOTIFIER_URL = f"http://{TV_IP}:9123/notify"
TOKEN_PATH = Path.home() / ".config/tizen-notifier/token"
DB_PATH = Path(__file__).resolve().parents[2] / "data/app_usage.db"
MAX_MESSAGE_LENGTH = 1000
POWER_SAMPLE_MAX_AGE_SECONDS = 120
FONT_SIZE = 30
LINE_HEIGHT = 38
PADDING_X = 24
PADDING_Y = 25
MAX_BOX_WIDTH = 1400
MAX_BOX_HEIGHT = 900
MIN_BOX_WIDTH = 120


def estimate_text_width(text):
    units = 0
    for character in text:
        category = unicodedata.category(character)
        if category.startswith("M") or category.startswith("C"):
            continue
        if character.isspace():
            units += 0.35
        elif unicodedata.east_asian_width(character) in {"W", "F"}:
            units += 1
        else:
            units += 0.6
    return units * FONT_SIZE


def split_word(word, max_width):
    chunks = []
    current = ""
    for character in word:
        candidate = current + character
        if current and estimate_text_width(candidate) > max_width:
            chunks.append(current)
            current = character
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def wrap_message(message, max_width):
    lines = []
    for paragraph in message.split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue

        line = ""
        for word in words:
            candidate = f"{line} {word}".strip()
            if line and estimate_text_width(candidate) > max_width:
                lines.append(line)
                line = ""

            if estimate_text_width(word) <= max_width:
                line = f"{line} {word}".strip()
            else:
                if line:
                    lines.append(line)
                    line = ""
                chunks = split_word(word, max_width)
                lines.extend(chunks[:-1])
                line = chunks[-1]

        if line:
            lines.append(line)
    return lines


def build_notification_payload(message):
    if len(message) > MAX_MESSAGE_LENGTH:
        raise ValueError(
            f"Message is too long ({len(message)} characters); "
            f"the maximum is {MAX_MESSAGE_LENGTH}."
        )

    max_content_width = MAX_BOX_WIDTH - 2 * PADDING_X
    lines = wrap_message(message, max_content_width)
    content_width = max((estimate_text_width(line) for line in lines), default=0)
    width = max(MIN_BOX_WIDTH, int(content_width + 2 * PADDING_X + 0.99))
    height = len(lines) * LINE_HEIGHT + 2 * PADDING_Y
    if height > MAX_BOX_HEIGHT:
        raise ValueError("Message is too long to fit on the TV screen.")

    children = [
        {
            "type": "text",
            "x": PADDING_X,
            "y": PADDING_Y + index * LINE_HEIGHT,
            "w": width - 2 * PADDING_X,
            "size": FONT_SIZE,
            "color": "#ffffff",
            "text": line,
        }
        for index, line in enumerate(lines)
    ]

    return {
        "duration": 15,
        "w": width,
        "h": height,
        "root": {
            "type": "box",
            "bg": "#20202080",
            "children": children,
        },
    }


def get_tv_power_state():
    request = Request(POWER_URL, headers={"Accept": "application/json"})
    with urlopen(request, timeout=5) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or not isinstance(payload.get("device"), dict):
        raise ValueError("Samsung TV returned an invalid power status")

    power = payload["device"].get("PowerState")
    if not isinstance(power, str):
        raise ValueError("Samsung TV returned no power state")
    power = power.lower()
    if power == "on":
        return "on"
    if power in {"off", "standby", "sleep", "suspend"}:
        return "off"
    raise ValueError("Samsung TV returned an unrecognized power state")


def has_recent_off_sample():
    try:
        with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)) as connection:
            row = connection.execute(
                """
                SELECT minute_start, tv_power
                FROM tv_app_poll_minute
                ORDER BY minute_start DESC
                LIMIT 1
                """
            ).fetchone()
    except sqlite3.Error as exc:
        raise RuntimeError("Could not read recent Samsung TV power status") from exc

    if row is None or row[1] != "off":
        return False
    age = time.time() - row[0]
    return 0 <= age <= POWER_SAMPLE_MAX_AGE_SECONDS


def check_tv_power():
    try:
        power_state = get_tv_power_state()
    except (OSError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        try:
            recently_off = has_recent_off_sample()
        except RuntimeError:
            raise RuntimeError(
                "Samsung TV power status is unavailable; it may be off or "
                "disconnected. No message was sent."
            ) from exc
        if recently_off:
            raise RuntimeError(
                "Samsung TV is off according to its latest monitor sample. "
                "No message was sent."
            ) from exc
        raise RuntimeError(
            "Samsung TV power status is unavailable; it may be off or "
            "disconnected. No message was sent."
        ) from exc

    if power_state == "off":
        raise RuntimeError("Samsung TV is off. Turn it on and retry.")


def send_notification(message, payload=None):
    if payload is None:
        payload = build_notification_payload(message)

    try:
        token = TOKEN_PATH.read_text().strip()
    except OSError as exc:
        raise RuntimeError(f"Cannot read Tizen notifier token: {exc}") from exc
    if not token:
        raise RuntimeError("Tizen notifier token is empty")

    request = Request(
        NOTIFIER_URL,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=8) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Tizen notifier returned HTTP {exc.code}") from exc
    except URLError as exc:
        if getattr(exc.reason, "errno", None) == errno.ECONNREFUSED:
            raise RuntimeError(
                "Tizen Notificator is not listening on port 9123. Open or "
                "relaunch the Notificator app on the TV; Jellyfin being active "
                "does not mean its notifier service is running."
            ) from exc
        raise RuntimeError(f"Tizen notification request failed: {exc}") from exc
    except (OSError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Tizen notification request failed: {exc}") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Tizen notifier returned an invalid response")
    if result.get("ok") is not True:
        raise RuntimeError("Tizen notifier rejected the message")
    if result.get("warnings"):
        print(f"Tizen notifier warnings: {result['warnings']}", file=sys.stderr)


def main():
    if len(sys.argv) != 2:
        print("Usage: samsung_tv_notify.py MESSAGE", file=sys.stderr)
        return 2
    message = sys.argv[1].strip()
    if not message:
        print("Message cannot be empty.", file=sys.stderr)
        return 2
    if len(message) > MAX_MESSAGE_LENGTH:
        print(
            f"Message is too long ({len(message)} characters); "
            f"the maximum is {MAX_MESSAGE_LENGTH}.",
            file=sys.stderr,
        )
        return 2

    try:
        payload = build_notification_payload(message)
    except ValueError as exc:
        print(f"Samsung TV message not sent: {exc}", file=sys.stderr)
        return 2

    try:
        check_tv_power()
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Samsung TV message not sent: {exc}", file=sys.stderr)
        return 1

    try:
        send_notification(message, payload)
    except (OSError, RuntimeError) as exc:
        print(f"Samsung TV is on, but the notifier failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
