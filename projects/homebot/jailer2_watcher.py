
#!/usr/bin/env python3

import json
import os
import time
import urllib.request
import urllib.error
from datetime import date, timedelta
from pathlib import Path

API = "https://api3.pvrcinemas.com/api/v1/booking/content/csessions"
CINEMA_ID = "308"
CINEMA_NAME = "INOX Arcadia Brigade Utopia"
LAT = "12.93300"
LNG = "77.74522"
CITY = "Bengaluru"

# Read credentials from environment variables.
from modules.config import BOT_TOKEN, CHAT_ID

STATE_FILE = Path(__file__).resolve().with_name("jailer2_state.json")
MAX_DAYS = 21

HEADERS = {
    "Content-Type": "application/json",
    "Authorization": "Bearer ",
    "chain": "PVR",
    "city": CITY,
    "country": "INDIA",
    "appVersion": "1.0",
    "platform": "WEBSITE",
    "flow": "PVRINOX",
}


def telegram(message):
    if not BOT_TOKEN or not CHAT_ID:
        raise RuntimeError("Telegram credentials are not configured")

    payload = json.dumps({
        "chat_id": CHAT_ID,
        "text": message,
        "disable_web_page_preview": True,
    }).encode()

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.load(response)

    if not result.get("ok"):
        raise RuntimeError(f"Telegram error: {result}")


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {"notified": []}


def save_state(state):
    temp = STATE_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2))
    temp.replace(STATE_FILE)


def fetch_date(day):
    payload = {
        "city": CITY,
        "cid": CINEMA_ID,
        "dated": day.isoformat(),
        "lat": LAT,
        "lng": LNG,
    }

    req = urllib.request.Request(
        API,
        data=json.dumps(payload).encode(),
        headers=HEADERS,
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status}")

        data = json.load(response)

    # HTTP 200 does not guarantee application success.
    if data.get("status") == 500:
        return None, "date_not_open_or_api_error"

    if data.get("status") != 302:
        raise RuntimeError(
            f"Unexpected API response: {data.get('status')} "
            f"{data.get('msg')}"
        )

    return data.get("output") or {}, "ok"


def main():
    state = load_state()
    notified = set(state.get("notified", []))
    today = date.today()

    print(f"Checking {CINEMA_NAME} from {today}", flush=True)

    for offset in range(MAX_DAYS):
        day = today + timedelta(days=offset)

        try:
            output, status = fetch_date(day)
        except Exception as exc:
            print(f"{day}: request failed: {exc}", flush=True)
            break

        if status != "ok":
            print(
                f"{day}: API error or date unavailable; "
                "skipping this date and checking later dates",
                flush=True,
            )
            continue

        movies = output.get("cinemaMovieSessions") or []
        print(f"{day}: {len(movies)} movie entries", flush=True)

        for entry in movies:
            movie = entry.get("movieRe") or {}
            film_names = [movie.get("filmName", "")]
            film_names.extend(
                film.get("filmName", "")
                for film in movie.get("films") or []
            )

            if not any("jailer 2" in name.lower()
                       for name in film_names):
                continue

            for exp in entry.get("experienceSessions") or []:
                for show in exp.get("shows") or []:
                    show_date = show.get("showDate") or day.isoformat()
                    show_time = show.get("showTime", "Time TBC")
                    screen = show.get("screenName", "")
                    session_id = show.get("sessionId", "")
                    movie_id = show.get("movieId", movie.get("id", ""))

                    key = (
                        f"{CINEMA_ID}|{show_date}|{session_id}|{movie_id}"
                    )

                    if key in notified:
                        continue

                    message = (
                        "🎬 JAILER 2 LISTING FOUND!\n\n"
                        f"Cinema: {CINEMA_NAME}\n"
                        f"Date: {show_date}\n"
                        f"Time: {show_time}\n"
                        f"Screen: {screen or 'TBC'}\n"
                        f"Session ID: {session_id}\n\n"
                        "Check PVR/INOX to confirm booking availability."
                    )

                    # Save only after Telegram successfully sends.
                    telegram(message)
                    notified.add(key)
                    state["notified"] = sorted(notified)
                    save_state(state)
                    print(f"Telegram alert sent: {key}", flush=True)

    print("Check complete.", flush=True)


if __name__ == "__main__":
    main()
