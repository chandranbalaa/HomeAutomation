from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
)

from modules.config import BOT_TOKEN
from modules.monitor import start_monitor
from modules.scheduler import start_scheduler

import modules.firestick as firestick
import modules.qbittorrent as qb
import modules.power as power
import modules.torrent_handler as torrent_handler
import modules.ipo as ipo

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    chat_id = update.effective_chat.id

    admins = context.application.bot_data.setdefault(
        "admins",
        set(),
    )

    admins.add(chat_id)

    await update.message.reply_text(
"""
🏠 HomeBot

══════════════════════

📺 Firestick

/stats
Today's usage report

/currentapp
Current running app

/home
Go to Firestick Home

/sleep
Put Firestick to sleep

/wake
Wake Firestick

/shutdown now
Shutdown immediately

/shutdown <minutes>
Schedule shutdown

/cancel
Cancel scheduled shutdown

/block <app>
Block an application

/unblock <app>
Unblock an application

/blocked
List blocked applications

Examples:
• /block youtube
• /shutdown 30

══════════════════════

⬇️ Downloads

/status
qBittorrent status

/movie [URL]
Download into Jellyfin Movies

/series [URL]
Download into Jellyfin Series

/manual [URL]
Use the existing manual download location

/manualmovie [URL]
Manual movie download and import

/manualseries [URL]
Manual series download and import

You can also send magnet links, torrent URLs,
or .torrent files directly.

══════════════════════

💻 System

/wakenuc
Wake Intel NUC (Wake-on-LAN)

/reboot
Restart Raspberry Pi

══════════════════════

📖 General

/help
Show this help

/start
Start HomeBot

══════════════════════

🚧 Coming Soon

• Firestick app notifications
• Auto-close blocked apps
• Daily usage report
• Unified /status dashboard
• Firestick scheduler
""".strip()
    )

def main():

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("help", start)
    )

    # Register feature modules
    for module in (
        firestick,
        qb,
        power,
        torrent_handler,
        ipo,
    ):
        module.register(app)

    # Start background services
    from modules.monitor import start_monitor
    from modules.scheduler import start_scheduler

    start_monitor(app)
    start_scheduler(app)

    print("🏠 HomeBot started...")

    app.run_polling()

if __name__ == "__main__":
    main()
