import json
from pathlib import Path

from modules import adb

CONFIG_DIR = Path(__file__).parent.parent / "config"

BLOCKED_FILE = CONFIG_DIR / "blocked_apps.json"


PACKAGE_MAP = {
    "youtube": "com.amazon.firetv.youtube",
    "jellyfin": "org.jellyfin.androidtv",
    "hotstar": "in.startv.hotstar",
    "ottnavigator": "studio.scillarium.ottnavigator",
    "termux": "com.termux",
}

def current_app():

    result = adb.shell(
        "dumpsys activity activities | grep mResumedActivity"
    )

    if not result["success"]:

        stderr = result["stderr"].lower()

        if "device offline" in stderr:
            return "📴 Firestick Offline"

        if "no devices" in stderr:
            return "❌ Firestick Disconnected"

        if "closed" in stderr:
            return "📴 Firestick Powered Off"

        return "⚠️ Unable to communicate with Firestick"

    out = result["stdout"]

    for name, package in PACKAGE_MAP.items():
        if package in out:
            return DISPLAY_NAMES.get(name, name)

    return "🏠 Firestick Home"

def current_package():

    result = adb.shell(
        "dumpsys activity activities | grep mResumedActivity"
    )

    if not result["success"]:
        return None

    out = result["stdout"]

    for package in PACKAGE_MAP.values():
        if package in out:
            return package

    return None

def shutdown():

    return adb.shell("reboot -p")


def sleep():

    return adb.shell("input keyevent 223")


def wake():

    return adb.shell("input keyevent 224")


def home():

    return adb.shell("input keyevent 3")


def force_stop(package):

    return adb.shell(f"am force-stop {package}")


def load_blocked():

    with open(BLOCKED_FILE) as f:
        return json.load(f)


def save_blocked(data):

    with open(BLOCKED_FILE, "w") as f:
        json.dump(data, f, indent=4)


def block(app):

    data = load_blocked()

    if app in data:
        data[app] = True

    save_blocked(data)


def unblock(app):

    data = load_blocked()

    if app in data:
        data[app] = False

    save_blocked(data)

