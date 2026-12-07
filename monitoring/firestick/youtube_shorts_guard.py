#!/usr/bin/env python3

import csv
import io
import json
import logging
import re
import subprocess
import time
from pathlib import Path

from PIL import Image

ADB = "/usr/bin/adb"
DEVICE = "192.168.1.13:5555"
YOUTUBE = "com.amazon.firetv.youtube"

BASE = Path(__file__).resolve().parents[2]
STATE_FILE = BASE / "data/state/.youtube_shorts_guard_state.json"
LOG_FILE = Path("/tmp/youtube_shorts_guard.log")

INTERVAL = 10
CONFIDENCE = 40
REQUIRED_POSITIVES = 2
REQUIRED_NEGATIVES = 2
WARNING_SECONDS = 30

logging.basicConfig(
    filename=str(LOG_FILE),
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

def adb(command, timeout=15):
    return subprocess.run(
        [ADB, "-s", DEVICE, "shell", command],
        capture_output=True,
        text=True,
        timeout=timeout,
    )

def foreground_is_youtube():
    result = adb("dumpsys activity activities", timeout=15)
    if result.returncode != 0:
        return False

    return bool(re.search(
        r"mResumedActivity:.*" + re.escape(YOUTUBE),
        result.stdout
    ))

def detect_shorts():
    result = subprocess.run(
        [ADB, "-s", DEVICE, "exec-out", "screencap", "-p"],
        capture_output=True,
        timeout=20,
    )

    if result.returncode != 0 or not result.stdout:
        raise RuntimeError("Fire TV screenshot capture failed")

    image = Image.open(io.BytesIO(result.stdout)).convert("RGB")

    if image.size != (1920, 1080):
        raise RuntimeError(f"Unexpected screenshot size: {image.size}")

    # Enlarge the Shorts creator and Subscribe controls for more reliable OCR.
    crop = image.crop((1200, 650, 1800, 950)).resize((1200, 600))
    buffer = io.BytesIO()
    crop.save(buffer, format="PNG")

    ocr = subprocess.run(
        ["tesseract", "stdin", "stdout", "--psm", "11", "tsv"],
        input=buffer.getvalue(),
        capture_output=True,
        timeout=20,
    )

    if ocr.returncode != 0:
        raise RuntimeError("Tesseract OCR failed")

    handles = []
    subscribes = []

    for row in csv.DictReader(
        io.StringIO(ocr.stdout.decode("utf-8", errors="replace")),
        delimiter="\t"
    ):
        text = row["text"].strip()

        if not text:
            continue

        try:
            confidence = float(row["conf"])
            x = int(row["left"])
            y = int(row["top"])
        except (ValueError, KeyError):
            continue

        if confidence < CONFIDENCE:
            continue

        # Enlarged crop coordinates.
        if not 220 <= x <= 430:
            continue

        if text.startswith("@") and len(text) > 1 and 130 <= y <= 250:
            handles.append((x, y))

        if text.lower() == "subscribe" and 330 <= y <= 450:
            subscribes.append((x, y))

    # Require a creator handle above Subscribe, in the same control area.
    for hx, hy in handles:
        for sx, sy in subscribes:
            if abs(hx - sx) <= 100 and 80 <= sy - hy <= 280:
                return True

    return False

def load_state():
    try:
        state = json.loads(STATE_FILE.read_text())
        return {
            "positive_count": int(state.get("positive_count", 0)),
            "negative_count": int(state.get("negative_count", 0)),
            "warning_started": float(state.get("warning_started", 0)),
            "warning_sent": bool(state.get("warning_sent", False)),
            "warning_completed": bool(state.get("warning_completed", False)),
        }
    except (OSError, ValueError, TypeError):
        return {
            "positive_count": 0,
            "negative_count": 0,
            "warning_started": 0,
            "warning_sent": False,
            "warning_completed": False,
        }

def save_state(state):
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state))
    temporary.replace(STATE_FILE)

def send_warning():
    command = (
        "am broadcast -W "
        "-n com.doktorigi.slate/.NoticeReceiver "
        "-a com.doktorigi.slate.BROADCAST_MESSAGE "
        "--es title \"⚠️ ILAN!\" "
        "--es message \"Don't get trapped in Reels. They waste your time and hurt your focus.\" "
        "--es subtitle \"30-second warning — monitoring only; YouTube won't close yet\""
    )

    result = adb(command, timeout=20)

    if result.returncode != 0:
        raise RuntimeError(f"Warning broadcast failed: {result.stderr}")

    logging.info("Slate warning broadcast sent: %s", result.stdout.strip())

def main():
    logging.info("YouTube Shorts guard started in MONITORING-ONLY mode")

    state = load_state()

    while True:
        try:
            if not foreground_is_youtube():
                if state["warning_started"]:
                    logging.info("YouTube left foreground; clearing warning state")

                state = {
                    "positive_count": 0,
                    "negative_count": 0,
                    "warning_started": 0,
                    "warning_sent": False,
                    "warning_completed": False,
                }
                save_state(state)
                time.sleep(INTERVAL)
                continue

            is_shorts = detect_shorts()

            if is_shorts:
                state["positive_count"] += 1
                state["negative_count"] = 0
                logging.info(
                    "Positive Shorts detection (%d consecutive)",
                    state["positive_count"]
                )

                if (
                    state["positive_count"] >= REQUIRED_POSITIVES
                    and not state["warning_started"]
                    and not state["warning_completed"]
                ):
                    state["warning_started"] = time.time()
                    state["warning_sent"] = False
                    logging.info("30-second warning countdown started")

                if (
                    state["warning_started"]
                    and not state["warning_sent"]
                ):
                    send_warning()
                    state["warning_sent"] = True

                if state["warning_started"]:
                    remaining = max(
                        0,
                        WARNING_SECONDS -
                        (time.time() - state["warning_started"])
                    )
                    logging.info(
                        "Warning countdown: %.0f seconds remaining; "
                        "monitoring only, no closure",
                        remaining
                    )

                    if remaining == 0:
                        logging.info(
                            "Countdown elapsed; YouTube remains open "
                            "(monitoring-only mode)"
                        )
                        state["warning_completed"] = True
                        logging.info("Warning completed; waiting for Shorts to end")

            else:
                state["negative_count"] += 1
                state["positive_count"] = 0

                logging.info(
                    "No positive Shorts markers (%d consecutive)",
                    state["negative_count"]
                )

                if state["negative_count"] >= REQUIRED_NEGATIVES:
                    if state["warning_started"]:
                        logging.info(
                            "Shorts detection ended; warning countdown cancelled"
                        )

                    state["warning_started"] = 0
                    state["warning_sent"] = False
                    state["warning_completed"] = False

            save_state(state)

        except Exception:
            logging.exception("Guard check failed; no enforcement action taken")

        time.sleep(INTERVAL)

if __name__ == "__main__":
    main()
