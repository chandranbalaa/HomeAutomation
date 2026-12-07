import sqlite3

from telegram import Update
from telegram.ext import CommandHandler, ContextTypes

from modules.config import DB_PATH
import modules.firestick_controller as controller
from modules.scheduler import (
    schedule_shutdown,
    cancel_shutdown,
)


APP_NAMES = {
    "com.amazon.firetv.youtube": "YouTube",
    "in.startv.hotstar": "Hotstar",
    "org.jellyfin.androidtv": "Jellyfin",
    "studio.scillarium.ottnavigator": "OTT Navigator",
    "com.termux": "Termux",
    "com.sportzx.live": "SportZX",
}


# ------------------------
# Existing Usage Report
# ------------------------

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("""
        SELECT app_name,total_minutes
        FROM usage
        WHERE usage_date=date('now','localtime')
        ORDER BY total_minutes DESC
    """)

    rows = cur.fetchall()
    conn.close()

    if not rows:
        await update.message.reply_text("No usage today.")
        return

    msg = "📺 Today's Firestick Usage\n\n"

    for app, mins in rows:
        name = APP_NAMES.get(app, app)
        msg += f"• {name}: {mins//60}h {mins%60}m\n"

    await update.message.reply_text(msg)


# ------------------------
# New Commands
# ------------------------

async def currentapp(update: Update, context: ContextTypes.DEFAULT_TYPE):

    app = controller.current_app()

    await update.message.reply_text(
        f"Current App:\n\n{app}"
    )


async def sleep(update: Update, context: ContextTypes.DEFAULT_TYPE):

    controller.sleep()

    await update.message.reply_text(
        "😴 Firestick sleeping."
    )


async def wake(update: Update, context: ContextTypes.DEFAULT_TYPE):

    controller.wake()

    await update.message.reply_text(
        "☀️ Firestick wake command sent."
    )


async def home(update: Update, context: ContextTypes.DEFAULT_TYPE):

    controller.home()

    await update.message.reply_text(
        "🏠 Home pressed."
    )


async def shutdown(update: Update, context: ContextTypes.DEFAULT_TYPE):

    # Default: immediate shutdown
    if len(context.args) == 0:

        controller.shutdown()

        await update.message.reply_text(
            "🛑 Shutdown command sent."
        )
        return

    # /shutdown now
    if context.args[0].lower() == "now":

        controller.shutdown()

        await update.message.reply_text(
            "🛑 Firestick shutting down..."
        )
        return

    # /shutdown 30
    try:
        minutes = int(context.args[0])

    except ValueError:

        await update.message.reply_text(
            "Usage:\n"
            "/shutdown now\n"
            "/shutdown <minutes>"
        )
        return

    async def execute():

        controller.shutdown()

    schedule_shutdown(minutes, execute)

    await update.message.reply_text(
        f"⏳ Firestick will shut down in {minutes} minute(s).\n"
        "Use /cancel to abort."
    )

    controller.shutdown()

    await update.message.reply_text(
        "🛑 Shutdown command sent."
    )

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):

    cancel_shutdown()

    await update.message.reply_text(
        "✅ Pending shutdown cancelled."
    )

async def block(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if len(context.args) != 1:

        await update.message.reply_text(
            "Usage:\n/block youtube"
        )
        return

    app = context.args[0].lower()

    controller.block(app)

    await update.message.reply_text(
        f"🚫 {app} blocked."
    )


async def unblock(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if len(context.args) != 1:

        await update.message.reply_text(
            "Usage:\n/unblock youtube"
        )
        return

    app = context.args[0].lower()

    controller.unblock(app)

    await update.message.reply_text(
        f"✅ {app} unblocked."
    )


async def blocked(update: Update, context: ContextTypes.DEFAULT_TYPE):

    data = controller.load_blocked()

    msg = "🚫 Blocked Apps\n\n"

    for app, enabled in data.items():

        if enabled:
            msg += f"• {app}\n"

    await update.message.reply_text(msg)


def register(app):

    app.add_handler(CommandHandler("stats", stats))

    app.add_handler(CommandHandler("currentapp", currentapp))

    app.add_handler(CommandHandler("sleep", sleep))

    app.add_handler(CommandHandler("wake", wake))

    app.add_handler(CommandHandler("home", home))

    app.add_handler(CommandHandler("shutdown", shutdown))

    app.add_handler(CommandHandler("block", block))

    app.add_handler(CommandHandler("unblock", unblock))

    app.add_handler(CommandHandler("blocked", blocked))

    app.add_handler(CommandHandler("cancel", cancel))
