import html
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from chat_context import is_admin, resolve_group_id

from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from database import (
    connect,
    get_active_tournaments,
    get_fixtures,
    get_leaderboard,
    get_match_by_announcement,
    can_submit_score,
    record_score,
    record_forfeit,
    reverse_forfeit,
    save_match_announcement,
)

from reports import leaderboard_table, build_tournament_summary
from match_display import format_court_match
from achievements import (
    collect_new_achievements,
    format_achievement_message,
    mark_achievements_notified,
)

logger = logging.getLogger("pickleball_bot.scoring")


def get_group_id(update):
    return resolve_group_id(update)


def match_sides(match, html_mode=False):
    escape = html.escape if html_mode else str

    if match.get("format") == "singles":
        return escape(match["team_a1"]), escape(match["team_b1"])

    separator = " &amp; " if html_mode else " & "
    side_a = f"{escape(match['team_a1'])}{separator}{escape(match['team_a2'])}"
    side_b = f"{escape(match['team_b1'])}{separator}{escape(match['team_b2'])}"
    return side_a, side_b


def format_leaderboard(code, leaderboard, tournament_format=None):
    is_teams = tournament_format == "fixed_doubles"
    heading = "TEAM" if is_teams else "PLAYER"
    return (
        f"🏆 <b>{heading} LEADERBOARD</b>\n"
        f"<code>{html.escape(code)}</code>\n\n"
        + leaderboard_table(
            leaderboard, "Team" if is_teams else "Player"
        )
    )


async def publish_result(message, result, group_id, bot):
    match = result["match"]
    code = html.escape(result["tournament_code"])

    team_a, team_b = match_sides(match, html_mode=True)

    score_a = match["score_a"]
    score_b = match["score_b"]

    if score_a > score_b:
        winner = team_a
        score_lines = (
            f"🏆 <b>{team_a}  {score_a}</b>\n"
            f"{team_b}  {score_b}"
        )
    else:
        winner = team_b
        score_lines = (
            f"{team_a}  {score_a}\n"
            f"🏆 <b>{team_b}  {score_b}</b>"
        )

    text = (
        "🏓 <b>MATCH RESULT</b>\n"
        f"<code>{code}</code>\n"
        f"<b>Match {match['match_number']} · Court {match['court_number']}</b>\n\n"
        f"{score_lines}\n\n"
        f"🏅 Winner: {winner}\n"
    )

    if result["completed"]:
        text += "\n🏆 <b>TOURNAMENT COMPLETED!</b>\n"
    else:
        text += (
            "\n➡️ <b>NEXT MATCH</b>\n"
            f"{format_court_match(result['next_match'])}\n"
        )

    text += "\n" + format_leaderboard(
        result["tournament_code"],
        result["leaderboard"],
        match.get("format"),
    )

    await message.reply_text(text, parse_mode="HTML")

    if message.chat.type == "private":
        await bot.send_message(
            chat_id=group_id,
            text=text,
            parse_mode="HTML",
        )

    if result["completed"]:
        try:
            report = build_tournament_summary(
                group_id,
                result["tournament_code"],
            )
            await message.reply_text(report, parse_mode="HTML")
            if message.chat.type == "private":
                await bot.send_message(
                    chat_id=group_id,
                    text=report,
                    parse_mode="HTML",
                )
        except Exception:
            logger.exception("Automatic final tournament report failed")
            await message.reply_text(
                "⚠️ The tournament is completed, but the full report "
                "could not be generated. Use /summary TOURNAMENT_CODE."
            )

        # Send one consolidated achievement message directly to the group.
        # Awards are marked notified only after Telegram confirms delivery.
        try:
            pending = collect_new_achievements(group_id, match['tournament_id'])
            achievement_text, included = format_achievement_message(pending)

            if achievement_text and included:
                await bot.send_message(
                    chat_id=group_id,
                    text=achievement_text,
                    parse_mode="HTML",
                )
                mark_achievements_notified(group_id, included)

        except Exception:
            logger.exception(
                "Achievement notification failed; awards remain pending"
            )


async def forfeit_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message

    if not is_admin(update.effective_user.id):
        await message.reply_text("⛔ Only bot admins can record forfeits.")
        return

    group_id = get_group_id(update)
    if group_id is None:
        await message.reply_text(
            "Use /forfeit inside the tournament group, or configure "
            "DEFAULT_GROUP_ID for private admin commands."
        )
        return

    try:
        args = context.args
        if len(args) < 3:
            raise ValueError(
                "Usage: /forfeit CODE MATCH_NUMBER A|B [reason]"
            )

        code = args[0].upper()
        match_number = int(args[1])
        side = args[2].upper()
        reason = " ".join(args[3:]).strip() or None

        if match_number < 1:
            raise ValueError("Match number must be positive.")
        if side not in ("A", "B"):
            raise ValueError("Forfeiting side must be A or B.")

        result = record_forfeit(
            group_id=group_id,
            code=code,
            match_number=match_number,
            forfeiting_side=side,
            submitted_by=update.effective_user.id,
            reason=reason,
        )

        match = result["match"]
        team_a, team_b = match_sides(match, html_mode=True)
        forfeiting_team = team_a if side == "A" else team_b
        winner = team_b if side == "A" else team_a

        text = (
            "🏓 <b>MATCH FORFEIT RECORDED</b>\n"
            f"<code>{html.escape(code)}</code>\n"
            f"<b>Match {match_number} · Court {match['court_number']}</b>\n\n"
            f"🚫 Forfeited: {forfeiting_team}\n"
            f"🏆 Winner: <b>{winner}</b>\n"
            "No points or score have been recorded.\n"
        )

        if reason:
            text += f"Reason: {html.escape(reason)}\n"

        if result["completed"]:
            text += "\n🏆 <b>TOURNAMENT COMPLETED!</b>\n"
        else:
            text += (
                "\n➡️ <b>NEXT MATCH</b>\n"
                f"{format_court_match(result['next_match'])}\n"
            )

        text += "\n" + format_leaderboard(
            code, result["leaderboard"], match.get("format")
        )

        await message.reply_text(text, parse_mode="HTML")
        if message.chat.type == "private":
            await context.bot.send_message(
                chat_id=group_id, text=text, parse_mode="HTML"
            )

    except (ValueError, TypeError) as exc:
        await message.reply_text(f"❌ {html.escape(str(exc))}")
    except Exception:
        logger.exception("Forfeit submission failed")
        await message.reply_text(
            "❌ Unable to record the forfeit. Please check the bot logs."
        )


async def unforfeit_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message

    if not is_admin(update.effective_user.id):
        await message.reply_text("⛔ Only bot admins can reverse forfeits.")
        return

    group_id = get_group_id(update)
    if group_id is None:
        await message.reply_text(
            "Use /unforfeit inside the tournament group, or configure "
            "DEFAULT_GROUP_ID for private admin commands."
        )
        return

    try:
        args = context.args
        if len(args) != 2:
            raise ValueError("Usage: /unforfeit CODE MATCH_NUMBER")

        code = args[0].upper()
        match_number = int(args[1])
        if match_number < 1:
            raise ValueError("Match number must be positive.")

        reverse_forfeit(
            group_id=group_id,
            code=code,
            match_number=match_number,
            submitted_by=update.effective_user.id,
        )

        tournament, fixtures = get_fixtures(group_id, code)
        match = next(
            (item for item in fixtures
             if item["match_number"] == match_number),
            None,
        )
        if match is None:
            raise ValueError("The match could not be found after reversal.")

        text = (
            "↩️ <b>FORFEIT REVERSED</b>\n"
            f"<code>{html.escape(code)}</code>\n"
            f"<b>Match {match_number} · Court {match['court_number']}</b>\n\n"
            f"{match_sides(match, html_mode=True)[0]}\n"
            "🆚\n"
            f"{match_sides(match, html_mode=True)[1]}\n\n"
            "The match is scheduled again and can be played/scored.\n"
            "Tournament status: <b>"
            f"{html.escape(tournament['status'].upper())}</b>"
        )

        await message.reply_text(text, parse_mode="HTML")
        if message.chat.type == "private":
            await context.bot.send_message(
                chat_id=group_id, text=text, parse_mode="HTML"
            )

    except (ValueError, TypeError) as exc:
        await message.reply_text(f"❌ {html.escape(str(exc))}")
    except Exception:
        logger.exception("Forfeit reversal failed")
        await message.reply_text(
            "❌ Unable to reverse the forfeit. Please check the bot logs."
        )


async def score_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group_id(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Use /score inside your tournament group."
        )
        return

    user = update.effective_user
    if not user or not can_submit_score(group_id, user.id):
        await update.effective_message.reply_text(
            "🔒 Score entry is available to active registered players "
            "and administrators only. Use /join to register."
        )
        return

    args = context.args

    try:
        if len(args) == 2:
            code = None
            match_token, score_token = args
        elif len(args) == 3:
            code = args[0].upper()
            match_token, score_token = args[1], args[2]
        else:
            raise ValueError(
                "For guided score entry, open /dashboard → Tournaments → "
                "select the tournament → Enter scores, or tap Enter score "
                "on the relevant match announcement."
            )

        match_part = re.fullmatch(r"match(\\d+)", match_token, re.IGNORECASE)
        score_part = re.fullmatch(r"(\\d+)-(\\d+)", score_token)

        if not match_part or not score_part:
            raise ValueError(
                "Use /dashboard → Tournaments → select the tournament → "
                "Enter scores, or tap Enter score on the match announcement."
            )

        match_number = int(match_part.group(1))
        score_a, score_b = score_part.groups()

        if code is None:
            active = get_active_tournaments(group_id)
            if len(active) != 1:
                raise ValueError(
                    "Open /dashboard and select the tournament to enter a score."
                )
            code = active[0]["tournament_code"]

        tournament, fixtures = get_fixtures(group_id, code)

        if not tournament:
            raise ValueError("Tournament not found.")
        if tournament["status"] != "active":
            raise ValueError("This tournament is not active.")

        match = next(
            (item for item in fixtures
             if item["match_number"] == match_number),
            None,
        )

        if match is None:
            raise ValueError(f"Match {match_number} was not found.")

        result = record_score(
            group_id=group_id,
            score_a=score_a,
            score_b=score_b,
            submitted_by=update.effective_user.id,
            code=code,
            match_id=match["match_id"],
        )

        await publish_result(update.effective_message, result, group_id, context.bot)

    except (ValueError, TypeError) as exc:
        await update.effective_message.reply_text(f"❌ {exc}")
    except Exception:
        logger.exception("Score submission failed")
        await update.effective_message.reply_text(
            "❌ Unable to record the score. Please check the bot logs."
        )


async def reply_score(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    group_id = get_group_id(update)

    if group_id is None or not message.reply_to_message:
        return

    match = get_match_by_announcement(
        group_id,
        message.reply_to_message.message_id,
    )

    # Ignore replies to messages that are not tracked match announcements.
    if not match:
        return

    user = update.effective_user
    if not user or not can_submit_score(group_id, user.id):
        await message.reply_text(
            "🔒 Score entry is available to active registered players "
            "and administrators only. Use /join to register."
        )
        return

    parsed = re.fullmatch(r"\s*(\d+)\s+(\d+)\s*", message.text or "")

    if not parsed:
        await message.reply_text(
            "Please reply with two scores, for example: 15 12"
        )
        return

    try:
        result = record_score(
            group_id=group_id,
            score_a=parsed.group(1),
            score_b=parsed.group(2),
            submitted_by=update.effective_user.id,
            code=match["tournament_code"],
            match_id=match["match_id"],
        )

        await publish_result(message, result, group_id, context.bot)

    except (ValueError, TypeError) as exc:
        await message.reply_text(f"❌ {exc}")
    except Exception:
        logger.exception("Reply-based score submission failed")
        await message.reply_text(
            "❌ Unable to record the score. Please check the bot logs."
        )


async def leaderboard_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    group_id = get_group_id(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Use /leaderboard inside your tournament group."
        )
        return

    try:
        if context.args:
            if len(context.args) != 1:
                raise ValueError("Usage: /leaderboard [TOURNAMENT_CODE]")
            code = context.args[0].upper()
        else:
            active = get_active_tournaments(group_id)

            if len(active) != 1:
                raise ValueError(
                    "Please specify the tournament code:\n"
                    "/leaderboard TOURNAMENT_CODE"
                )

            code = active[0]["tournament_code"]

        tournament, _ = get_fixtures(group_id, code)
        if not tournament:
            raise ValueError("Tournament not found.")
        leaderboard = get_leaderboard(group_id, code)

        await update.effective_message.reply_text(
            format_leaderboard(
                code, leaderboard, tournament.get("format")
            ),
            parse_mode="HTML",
        )

    except ValueError as exc:
        await update.effective_message.reply_text(f"❌ {exc}")
    except Exception:
        logger.exception("Leaderboard request failed")
        await update.effective_message.reply_text(
            "Unable to retrieve the leaderboard."
        )


async def announce_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    group_id = get_group_id(update)

    if group_id is None:
        await update.effective_message.reply_text(
            "Use /announce inside your tournament group."
        )
        return

    if len(context.args) != 1:
        await update.effective_message.reply_text(
            "Usage: /announce TOURNAMENT_CODE"
        )
        return

    code = context.args[0].upper()

    try:
        tournament, fixtures = get_fixtures(group_id, code)

        if not tournament:
            raise ValueError("Tournament not found.")

        if tournament["status"] != "active":
            raise ValueError("Only active tournaments can be announced.")

        if not fixtures:
            raise ValueError("No fixtures found.")

        match_ids = [m["match_id"] for m in fixtures]
        placeholders = ",".join("?" for _ in match_ids)

        with connect() as db:
            existing = db.execute(
                f"""
                SELECT match_id FROM match_announcements
                WHERE match_id IN ({placeholders})
                """,
                match_ids,
            ).fetchall()

        announced = {row["match_id"] for row in existing}
        count = 0

        for match in fixtures:
            if match["match_id"] in announced:
                continue

            side_a, side_b = match_sides(match)
            text = (
                f"🏓 {code}\n"
                f"{format_court_match(match, html_mode=False)}\n\n"
                "Reply to this message with the final score, e.g. 15 12."
            )
            sent = await context.bot.send_message(
                chat_id=group_id,
                text=text,
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton(
                        "🎯 Enter score",
                        callback_data=f"dash:scorematch:{code}:{match['match_id']}",
                    )
                ]]),
            )

            save_match_announcement(
                group_id,
                sent.message_id,
                match["match_id"],
            )
            count += 1

        await update.effective_message.reply_text(
            f"✅ Announcement process complete for {code}.\n"
            f"New match announcements published: {count}\n"
            f"Already announced: {len(announced)}"
        )

    except ValueError as exc:
        await update.effective_message.reply_text(f"❌ {exc}")
    except Exception:
        logger.exception("Match announcement failed")
        await update.effective_message.reply_text(
            "❌ Unable to publish match announcements. "
            "Run /announce again to publish any remaining matches."
        )



def get_scoring_handlers():
    return [
        CommandHandler("score", score_command),
        CommandHandler("forfeit", forfeit_command),
        CommandHandler("unforfeit", unforfeit_command),
        CommandHandler("leaderboard", leaderboard_command),
        CommandHandler("announce", announce_command),
        MessageHandler(
            filters.TEXT & filters.REPLY & ~filters.COMMAND,
            reply_score,
        ),
    ]
