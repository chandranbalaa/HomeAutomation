#!/usr/bin/env python3

import argparse
import asyncio
import os
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[2]
TIZENWS_DIR = BASE_DIR / "projects/tizenws-test"
TV_IP = "192.168.1.9"
REMOTE_NAME = "Pi Foreground Monitor"
SAMPLE_TIMEOUT_SECONDS = 8

sys.path.insert(0, str(TIZENWS_DIR))
from src.tizenws import App, TizenWebsocket


async def run_remote_key(key, dry_run):
    os.chdir(TIZENWS_DIR)
    os.umask(0o077)
    known_apps = {
        "111299001912": App("111299001912", "YouTube", 0),
        "3201711015117": App("3201711015117", "JioHotstar", 0),
        "3201910019365": App("3201910019365", "Prime Video", 0),
    }
    tv = TizenWebsocket(
        name=REMOTE_NAME,
        host=TV_IP,
        known_apps=known_apps,
    )
    tv.open()
    try:
        deadline = asyncio.get_running_loop().time() + SAMPLE_TIMEOUT_SECONDS
        while not tv.connected and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.1)
        if not tv.connected:
            raise RuntimeError("Samsung remote channel did not connect")

        if dry_run:
            return "Samsung remote connected; no key sent"
        if not await tv.send_key(key):
            raise RuntimeError(f"Samsung remote failed to send {key}")
        return f"Sent {key} to Samsung TV"
    finally:
        tv.close()
        await asyncio.sleep(0.2)
        if not tv.session.closed:
            await tv.session.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("key", choices=("home",))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    key = "KEY_HOME"
    print(asyncio.run(run_remote_key(key, args.dry_run)))


if __name__ == "__main__":
    main()
