import asyncio
import logging
from src.tizenws import App, TizenWebsocket

TV_IP = "192.168.1.9"
KNOWN_APPS = {
    # This TV does not return ed.installedApp.get; these IDs responded on this TV.
    "111299001912": App("111299001912", "YouTube", 0),
    "3201910019365": App("3201910019365", "Prime Video", 0),
}
tv = None

def updated():
    app = tv.current_app
    if app:
        print(
            f"\nFOREGROUND: {app.app_name} | {app.app_id}",
            flush=True
        )
    else:
        print("\nFOREGROUND: Unknown", flush=True)

async def main():
    global tv

    tv = TizenWebsocket(
        name="Pi Foreground Monitor",
        host=TV_IP,
        known_apps=KNOWN_APPS,
        update_callback=updated,
    )

    print(f"Connecting to {TV_IP}:8002", flush=True)
    tv.open()
    app_list_warning_shown = False

    try:
        while True:
            await asyncio.sleep(5)

            if not tv.app_list_received and not app_list_warning_shown:
                print(
                    "WARNING: TV did not return its installed-app list; "
                    "polling the configured fallback IDs only.",
                    flush=True,
                )
                app_list_warning_shown = True

            print(
                f"STATUS: connected={tv.connected}, "
                f"app_list_received={tv.app_list_received}, "
                f"installed_apps={len(tv.installed_apps)}, "
                f"current_app={tv.current_app}",
                flush=True
            )

    finally:
        tv.close()
        await asyncio.sleep(1)

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

asyncio.run(main())
