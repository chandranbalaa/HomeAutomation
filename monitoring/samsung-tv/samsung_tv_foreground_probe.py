#!/usr/bin/env python3

import asyncio
import json
import logging
import os
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[2]
TIZENWS_DIR = BASE_DIR / "projects/tizenws-test"
TV_IP = "192.168.1.9"
SAMPLE_TIMEOUT_SECONDS = 5

sys.path.insert(0, str(TIZENWS_DIR))
from src.tizenws import App, TizenWebsocket


async def sample_foreground_app():
    os.chdir(TIZENWS_DIR)
    logging.getLogger("src.tizenws").setLevel(logging.CRITICAL)

    known_apps = {
        "111299001912": App("111299001912", "YouTube", 0),
        "3201910019365": App("3201910019365", "Prime Video", 0),
    }
    tv = TizenWebsocket(
        name="Pi Foreground Monitor",
        host=TV_IP,
        known_apps=known_apps,
    )
    tv.open()

    try:
        deadline = asyncio.get_running_loop().time() + SAMPLE_TIMEOUT_SECONDS
        while asyncio.get_running_loop().time() < deadline:
            if tv.current_app is not None:
                break
            await asyncio.sleep(0.1)

        app = tv.current_app
        return {
            "connected": tv.connected,
            "app_id": app.app_id if app else None,
            "app_name": app.app_name if app else None,
        }
    finally:
        tv.close()
        await asyncio.sleep(0.2)
        if not tv.session.closed:
            await tv.session.close()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(sample_foreground_app())))
