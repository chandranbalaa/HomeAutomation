import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update, BotCommand, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
)

from tournament_wizard import get_tournament_handlers
from scoring import get_scoring_handlers
from reports import get_report_handlers
from dashboard import (
    get_dashboard_handlers, get_dashboard_score_input_handler,
    dashboard_command,
)

from chat_context import resolve_group_id

from database import (
    initialize,
    register_group,
    add_player,
    remove_player,
    list_players,
    get_database_summary,
)

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

TOKEN = os.getenv("BOT_TOKEN")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

# Prevent HTTP request logs from exposing the Telegram bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger("pickleball_bot")


def get_group(update: Update):
    chat = update.effective_chat

    if chat and chat.type in ("group", "supergroup"):
        register_group(chat.id, chat.title or "Pickleball Group")
        return chat.id

    return resolve_group_id(update)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await dashboard_command(update, context)


async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await update.effective_message.reply_text(
        f"Your Telegram user ID: {user.id}"
    )


async def groupid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Use /groupid inside your tournament group."
        )
        return

    await update.effective_message.reply_text(
        f"Registered group ID: {group_id}"
    )


async def join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Please use /join inside your pickleball group."
        )
        return

    user = update.effective_user
    name = user.full_name or user.username or f"Player {user.id}"

    try:
        player, created = add_player(
            group_id,
            name,
            user.id,
            user.username,
        )
    except Exception:
        logger.exception("Player registration failed")
        await update.effective_message.reply_text(
            "Unable to register you. Please try again."
        )
        return

    if created:
        response = f"🏓 Welcome, {player['display_name']}! You are registered."
    else:
        response = (
            f"🏓 You are already registered as "
            f"{player['display_name']}."
        )

    await update.effective_message.reply_text(response)


async def addplayer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Use /addplayer inside your tournament group."
        )
        return

    name = " ".join(context.args).strip()

    if not name:
        await update.effective_message.reply_text(
            "Usage: /addplayer Player Name"
        )
        return

    try:
        player, created = add_player(group_id, name)
    except Exception:
        logger.exception("Manual player registration failed")
        await update.effective_message.reply_text(
            "Unable to add that player. Please try again."
        )
        return

    if created:
        response = f"✅ Added player: {player['display_name']}"
    else:
        response = f"That player is already registered: {player['display_name']}"

    await update.effective_message.reply_text(response)


async def removeplayer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Use /removeplayer inside your tournament group."
        )
        return

    name = " ".join(context.args).strip()

    if not name:
        await update.effective_message.reply_text(
            "Usage: /removeplayer Player Name"
        )
        return

    try:
        player = remove_player(group_id, name)
    except ValueError as exc:
        await update.effective_message.reply_text(str(exc))
        return
    except Exception:
        logger.exception("Player removal failed")
        await update.effective_message.reply_text(
            "Unable to remove that player. Please try again."
        )
        return

    await update.effective_message.reply_text(
        f"✅ Removed {player['display_name']} from the active player roster. "
        "Their match history and statistics are preserved."
    )


async def players(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Use /players inside your tournament group."
        )
        return

    registered = list_players(group_id)

    if not registered:
        await update.effective_message.reply_text(
            "No players registered yet.\nUse /join or /addplayer Name."
        )
        return

    lines = ["🏓 Registered Players\n"]
    for number, player in enumerate(registered, start=1):
        lines.append(f"{number}. {player['display_name']}")

    lines.append(f"\nTotal players: {len(registered)}")

    await update.effective_message.reply_text("\n".join(lines))


async def dbstatus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Use /dbstatus inside your tournament group."
        )
        return

    summary = get_database_summary()

    await update.effective_message.reply_text(
        "🗄️ Tournament database status\n\n"
        f"Groups: {summary['groups']}\n"
        f"Registered players: {summary['players']}\n"
        f"Tournaments: {summary['tournaments']}\n"
        f"Matches: {summary['matches']}"
    )


COMMAND_HELP_TEXT = (
    "🏓 <b>PICKLEBALL TOURNAMENT MANAGER</b>\n\n"
    "<b>Quick start</b>\n"
    "1. Tap <code>/join</code> or <b>Join as player</b>\n"
    "2. Tap <code>/dashboard</code> and open a tournament\n"
    "3. Tap <b>Enter scores</b>, choose a match and confirm\n\n"
    "<b>Most-used commands</b>\n"
    "/dashboard — Open the menu\n"
    "/join — Register as a player\n"
    "/newtournament — Create a tournament\n"
    "/nextmatch — Show the next match\n"
    "/fixtures — View fixtures\n"
    "/enterscore — Enter a match score\n"
    "/leaderboard — View standings\n"
    "/stats — View career statistics\n"
    "/history — View past tournaments\n\n"
    "<b>Score format</b>\n"
    "<code>/score match1 15-10</code>\n"
    "or reply to a match announcement with <code>15 10</code>\n\n"
    "Use <code>/help</code> whenever you need this guide."
)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        COMMAND_HELP_TEXT,
        parse_mode="HTML",
    )


async def configure_group_commands(application):
    commands = [
        BotCommand("start", "Open tournament dashboard"),
        BotCommand("dashboard", "Open tournament dashboard"),
        BotCommand("help", "Show all commands"),
        BotCommand("join", "Register yourself as a player"),
        BotCommand("addplayer", "Add a player"),
        BotCommand("removeplayer", "Remove a player"),
        BotCommand("players", "List registered players"),
        BotCommand("newtournament", "Create a tournament"),
        BotCommand("nextmatch", "Show the next pending match"),
        BotCommand("fixtures", "View tournament fixtures"),
        BotCommand("enterscore", "Choose a match and enter its score"),
        BotCommand("score", "Record a match result"),
        BotCommand("leaderboard", "View tournament standings"),
        BotCommand("announce", "Publish match announcements"),
        BotCommand("summary", "Full tournament report"),
        BotCommand("history", "Completed tournament history"),
        BotCommand("stats", "Lifetime player statistics"),
        BotCommand("playerstats", "View player statistics"),
        BotCommand("export", "Download Excel report"),
        BotCommand("groupid", "Show group ID"),
        BotCommand("dbstatus", "Database summary"),
    ]

    await application.bot.set_my_commands(
        commands,
        scope=BotCommandScopeAllGroupChats(),
    )
    await application.bot.set_my_commands(
        commands,
        scope=BotCommandScopeAllPrivateChats(),
    )
    logger.info("Telegram group command menus registered")


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is missing from .env")

    initialize()

    app = ApplicationBuilder().token(TOKEN).post_init(configure_group_commands).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("myid", myid))
    app.add_handler(CommandHandler("groupid", groupid))
    app.add_handler(CommandHandler("join", join))
    app.add_handler(CommandHandler("addplayer", addplayer))
    app.add_handler(CommandHandler("removeplayer", removeplayer))
    app.add_handler(CommandHandler("players", players))
    app.add_handler(CommandHandler("dbstatus", dbstatus))
    app.add_handler(CommandHandler("help", help_command))

    for handler in get_dashboard_handlers():
        app.add_handler(handler)

    # Later group: preserve the existing tracked-announcement reply scorer.
    app.add_handler(get_dashboard_score_input_handler(), group=1)

    for handler in get_report_handlers():
        app.add_handler(handler)

    for handler in get_tournament_handlers():
        app.add_handler(handler)

    for handler in get_scoring_handlers():
        app.add_handler(handler)

    logger.info("Pickleball Tournament Manager starting")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
