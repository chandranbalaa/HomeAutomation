import qbittorrentapi

from telegram import Update
from telegram.ext import (
    CommandHandler,
    ContextTypes,
)

from modules.config import (
    QBIT_HOST,
    QBIT_PORT,
    QBIT_USER,
    QBIT_PASSWORD,
)

qb = qbittorrentapi.Client(
    host=QBIT_HOST,
    port=QBIT_PORT,
    username=QBIT_USER,
    password=QBIT_PASSWORD,
)

qb.auth_log_in()


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):

    torrents = qb.torrents_info(status_filter="downloading")

    if not torrents:
        await update.message.reply_text("No active downloads.")
        return

    msg = "⬇️ Active Downloads\n\n"

    for t in torrents[:10]:

        msg += (
            f"{t.name}\n"
            f"{t.progress*100:.1f}% "
            f"({t.dlspeed/1024/1024:.2f} MB/s)\n\n"
        )

    await update.message.reply_text(msg)


def register(app):

    app.add_handler(CommandHandler("status", status))
