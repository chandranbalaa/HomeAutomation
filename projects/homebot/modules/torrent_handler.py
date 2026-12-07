import os
import tempfile
import requests
import qbittorrentapi

from telegram import Update
from telegram.ext import CommandHandler, MessageHandler, ContextTypes, filters

from modules.config import (
    QBIT_HOST,
    QBIT_PORT,
    QBIT_USER,
    QBIT_PASSWORD,
    QBIT_SAVE_PATH,
    QBIT_CATEGORY,
)


def get_qb():
    qb = qbittorrentapi.Client(
        host=QBIT_HOST,
        port=QBIT_PORT,
        username=QBIT_USER,
        password=QBIT_PASSWORD,
    )
    qb.auth_log_in()
    return qb




def get_download_options(context):
    category = context.user_data.get("torrent_category", QBIT_CATEGORY)

    paths = {
        "movies": "/data/Movies",
        "series": "/data/Series",
        "manual": QBIT_SAVE_PATH,
        "manual-movie": QBIT_SAVE_PATH,
        "manual-series": QBIT_SAVE_PATH,
    }

    options = {
        "category": category,
        "save_path": paths.get(category, QBIT_SAVE_PATH),
    }

    return options



async def process_link(update, context, text):
    if text.startswith("magnet:"):
        qb = get_qb()
        qb.torrents_add(
            urls=text,
            **get_download_options(context),
        )
        await update.message.reply_text("✅ Magnet added to qBittorrent.")
        return

    if text.startswith(("http://", "https://")):
        torrent_file = None
        try:
            r = requests.get(text, timeout=60)
            r.raise_for_status()

            with tempfile.NamedTemporaryFile(
                delete=False, suffix=".torrent"
            ) as f:
                f.write(r.content)
                torrent_file = f.name

            qb = get_qb()
            qb.torrents_add(
                torrent_files=torrent_file,
                **get_download_options(context),
            )
            await update.message.reply_text(
                "✅ Torrent URL added to qBittorrent."
            )
        except Exception as e:
            await update.message.reply_text(f"❌ Torrent error:\\n{e}")
        finally:
            if torrent_file and os.path.exists(torrent_file):
                os.remove(torrent_file)


async def select_category(update, context, category, label):
    context.user_data["torrent_category"] = category
    await update.message.reply_text(
        f"📂 Download category set to {label}."
    )

    # Also accept /movie URL or /series URL in one message.
    if context.args:
        await process_link(update, context, " ".join(context.args))


async def movie_command(update, context):
    await select_category(update, context, "movies", "Movies")


async def series_command(update, context):
    await select_category(update, context, "series", "Series")


async def manual_command(update, context):
    await select_category(update, context, QBIT_CATEGORY, "Manual")


async def manual_movie_command(update, context):
    await select_category(update, context, "manual-movie", "Manual Movies")


async def manual_series_command(update, context):
    await select_category(update, context, "manual-series", "Manual Series")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not update.message:
        return

    text = update.message.text

    print("TORRENT HANDLER:", text)

    if text and text.startswith(("magnet:", "http://", "https://")):
        await process_link(update, context, text)
        return


    # Torrent file upload
    if update.message.document and (
        update.message.document.file_name or ""
    ).endswith(".torrent"):

        torrent_file = None

        try:
            tg_file = await update.message.document.get_file()

            with tempfile.NamedTemporaryFile(
                delete=False,
                suffix=".torrent"
            ) as f:
                torrent_file = f.name

            await tg_file.download_to_drive(torrent_file)

            qb = get_qb()
            qb.torrents_add(
                torrent_files=torrent_file,
                **get_download_options(context),
            )

            await update.message.reply_text(
                "✅ Torrent file added to qBittorrent."
            )

        except Exception as e:
            await update.message.reply_text(
                f"❌ Torrent upload error:\\n{e}"
            )

        finally:
            if torrent_file and os.path.exists(torrent_file):
                os.remove(torrent_file)


def register(app):
    app.add_handler(CommandHandler("movie", movie_command))
    app.add_handler(CommandHandler("series", series_command))
    app.add_handler(CommandHandler("manual", manual_command))
    app.add_handler(CommandHandler("manualmovie", manual_movie_command))
    app.add_handler(CommandHandler("manualseries", manual_series_command))
    app.add_handler(
        MessageHandler(
            (filters.TEXT & ~filters.COMMAND) | filters.Document.ALL,
            handle_message,
        ),
        group=1
    )
