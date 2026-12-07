import os
import tempfile

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)
import qbittorrentapi
from pathlib import Path

# Load configuration
ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / "config/telegram.conf")
load_dotenv(ROOT_DIR / "config/qb_bot.conf")

BOT_TOKEN = os.getenv("BOT_TOKEN")

QBIT_HOST = os.getenv("QBIT_HOST")
QBIT_PORT = int(os.getenv("QBIT_PORT"))
QBIT_USER = os.getenv("QBIT_USER")
QBIT_PASSWORD = os.getenv("QBIT_PASSWORD")
SAVE_PATH = os.getenv("QBIT_SAVE_PATH")
CATEGORY = os.getenv("QBIT_CATEGORY")

qb = qbittorrentapi.Client(
    host=QBIT_HOST,
    port=QBIT_PORT,
    username=QBIT_USER,
    password=QBIT_PASSWORD,
)

qb.auth_log_in()

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "✅ qBittorrent Bot Ready!\n\n"
        "Send me:\n"
        "• A magnet link\n"
        "• A torrent URL\n"
        "• A .torrent file"
    )
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()

    try:
        qb.torrents_add(
            urls=text,
            save_path=SAVE_PATH,
            category=CATEGORY,
        )

        await update.message.reply_text("✅ Torrent added successfully!")

    except Exception as e:
        await update.message.reply_text(f"❌ Failed to add torrent:\n{e}")


async def handle_torrent(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        tg_file = await update.message.document.get_file()

        with tempfile.NamedTemporaryFile(delete=False, suffix=".torrent") as tmp:
            await tg_file.download_to_drive(tmp.name)

            with open(tmp.name, "rb") as f:
                qb.torrents_add(
                    torrent_files=f,
                    save_path=SAVE_PATH,
                    category=CATEGORY,
                )

        os.remove(tmp.name)

        await update.message.reply_text("✅ Torrent file uploaded to qBittorrent!")

    except Exception as e:
        await update.message.reply_text(f"❌ Upload failed:\n{e}")


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    torrents = qb.torrents_info(status_filter="downloading")

    if not torrents:
        await update.message.reply_text("No active downloads.")
        return

    msg = ""

    for t in torrents[:10]:
        msg += (
            f"{t.name}\n"
            f"{t.progress * 100:.1f}% | "
            f"{t.dlspeed / 1024 / 1024:.2f} MB/s\n\n"
        )

    await update.message.reply_text(msg)


def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status))

    app.add_handler(
        MessageHandler(
            filters.Document.FileExtension("torrent"),
            handle_torrent,
        )
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_text,
        )
    )

    print("Bot started...")

    app.run_polling()


if __name__ == "__main__":
    main()
