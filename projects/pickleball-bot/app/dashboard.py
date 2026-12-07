import html
import logging
import math
import re

from telegram import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    CallbackQueryHandler, CommandHandler, ContextTypes,
    MessageHandler, filters,
)

from chat_context import is_admin, resolve_group_id
from database import (
    connect, get_active_tournaments, get_fixtures, get_leaderboard, list_players,
    record_score, register_group, delete_tournament, record_forfeit,
    abandon_remaining_matches, set_tournament_simulation, can_submit_score,
    start_live_score, get_live_score, set_live_score_message,
    update_live_score, undo_live_score, finalize_live_score, add_player,
)
from scoring import publish_result
from match_display import format_court_match
from reports import (
    get_career_stats,
    get_doubles_partnership_awards,
    short_name,
    _player_stats_table,
    career_records_tables,
    get_player_match_history,
    get_player_partnership_stats,
    get_americano_partner_stats,
    get_americano_opponent_stats,
    format_americano_partner_performance,
    leaderboard_table,
    get_tournament_records,
    rank_career_entries,
)

logger = logging.getLogger("pickleball_bot.dashboard")
PAGE_SIZE = 6


DASHBOARD_HELP_TEXT = (
    "❔ <b>QUICK START</b>\n\n"
    "<b>1. Join</b>\n"
    "Tap <b>Join as player</b>. You only need to do this once.\n\n"
    "<b>2. Open a tournament</b>\n"
    "Tap <b>Tournaments</b>, then choose an active tournament.\n\n"
    "<b>3. Enter a score</b>\n"
    "Tap <b>Enter scores</b> (or tap <b>Score match</b>), choose the match, "
    "reply with both scores, then confirm.\n\n"
    "<b>Formats</b>: Singles · Fixed Doubles · Americano\n"
    "<b>Scoring</b>: Service Point or Rally Point; first to 15 for Singles "
    "and Fixed Doubles.\n"
    "<b>Profiles</b>: <code>/playerstats NAME</code>\n"
    "<b>Reports</b>: <code>/export CODE</code>\n"
    "Administrators can permanently delete a tournament from the tournament screen.\n\n"
    "<b>Need help?</b>\n"
    "Use <code>/dashboard</code> for the menu or <code>/help</code> for "
    "the command reference."
)




def _group_id(update):
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        register_group(chat.id, chat.title or "Pickleball Group")
        return chat.id
    return resolve_group_id(update)


def build_dashboard_keyboard(admin=False):
    if admin:
        rows = [
            [
                InlineKeyboardButton("➕ Create tournament", callback_data="dash:new"),
                InlineKeyboardButton("🙋 Join as player", callback_data="dash:join"),
            ],
            [
                InlineKeyboardButton("🏆 Tournaments", callback_data="dash:tournaments"),
                InlineKeyboardButton("🎯 Enter scores", callback_data="dash:fixtures"),
            ],
            [
                InlineKeyboardButton("🏅 Standings", callback_data="dash:leaderboards"),
                InlineKeyboardButton("👥 Players", callback_data="dash:players:0"),
            ],
            [
                InlineKeyboardButton("🙋 My Profile", callback_data="dash:myprofile"),
                InlineKeyboardButton("📈 Reports", callback_data="dash:reports"),
            ],
            [
                InlineKeyboardButton("🏆 Awards & Records", callback_data="dash:awards"),
                InlineKeyboardButton("⚙️ Admin", callback_data="dash:admin"),
                InlineKeyboardButton("❔ Help", callback_data="dash:help"),
            ],
        ]
    else:
        rows = [
            [
                InlineKeyboardButton("🙋 Join as player", callback_data="dash:join"),
                InlineKeyboardButton("🏆 Tournaments", callback_data="dash:tournaments"),
            ],
            [
                InlineKeyboardButton("🎯 Enter scores", callback_data="dash:fixtures"),
                InlineKeyboardButton("🏅 Standings", callback_data="dash:leaderboards"),
            ],
            [
                InlineKeyboardButton("👥 Players", callback_data="dash:players:0"),
                InlineKeyboardButton("🙋 My Profile", callback_data="dash:myprofile"),
            ],
            [
                InlineKeyboardButton("📈 Reports", callback_data="dash:reports"),
                InlineKeyboardButton("🏆 Awards", callback_data="dash:awards"),
                InlineKeyboardButton("❔ Help", callback_data="dash:help"),
            ],
        ]
    return InlineKeyboardMarkup(rows)


def _back_keyboard(*buttons):
    rows = [[InlineKeyboardButton(label, callback_data=callback)] for label, callback in buttons]
    rows.append([InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")])
    return InlineKeyboardMarkup(rows)


def _tournaments(group_id, active_only=False):
    sql = """
        SELECT tournament_code, tournament_name, status, format,
               scoring_type, points_target, created_at, is_simulation
        FROM tournaments WHERE group_id = ?
    """
    args = [group_id]
    if active_only:
        sql += " AND status = 'active'"
    sql += " ORDER BY tournament_id DESC"
    with connect() as db:
        return [dict(row) for row in db.execute(sql, args).fetchall()]


def _tournament_keyboard(tournaments):
    rows = []
    for item in tournaments:
        code = item["tournament_code"]
        name = item["tournament_name"] or code
        icon = "🟢" if item["status"] == "active" else "🏁"
        rows.append([InlineKeyboardButton(
            _telegram_button_text(f"{icon} {name} · {code}"),
            callback_data=f"dash:tournament:{code}",
        )])
    rows.append([InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")])
    return InlineKeyboardMarkup(rows)


def _format_status(status):
    return {
        "active": "🟢 Active",
        "completed": "🏁 Completed",
        "abandoned": "🏁 Abandoned",
        "cancelled": "🚫 Cancelled",
    }.get(status, status.title())


def _telegram_button_text(text, max_units=64):
    if len(text.encode("utf-16-le")) // 2 <= max_units:
        return text

    shortened = []
    units = 0
    for character in text:
        character_units = len(character.encode("utf-16-le")) // 2
        if units + character_units > max_units - 1:
            break
        shortened.append(character)
        units += character_units
    return "".join(shortened).rstrip() + "…"


async def _edit(query, text, keyboard=None):
    await query.edit_message_text(
        text=text,
        reply_markup=keyboard,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


async def _show_home(query, group_id, user_id):
    tournaments = _tournaments(group_id)
    active = sum(item["status"] == "active" for item in tournaments)
    players = list_players(group_id)
    with connect() as db:
        counts = db.execute("""
            SELECT
                SUM(CASE WHEN m.status='completed' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN m.status='forfeited' THEN 1 ELSE 0 END) AS forfeited,
                SUM(CASE WHEN m.status='abandoned' THEN 1 ELSE 0 END) AS abandoned,
                SUM(CASE WHEN m.status='scheduled' THEN 1 ELSE 0 END) AS pending
            FROM matches m
            JOIN tournaments t ON t.tournament_id=m.tournament_id
            WHERE t.group_id=?
        """, (group_id,)).fetchone()
    text = (
        "🏓 <b>PICKLEBALL MANAGER</b>\n"
        "<i>Tournament organizer dashboard</i>\n\n"
        f"🏆 <b>{active}</b> active · {len(tournaments)} total tournaments\n"
        f"👥 <b>{len(players)}</b> active players\n"
        f"🎾 <b>{counts['completed'] or 0}</b> completed · "
        f"<b>{counts['pending'] or 0}</b> pending matches"
    )
    await _edit(query, text, build_dashboard_keyboard(is_admin(user_id)))


async def _show_tournament_menu(query):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🟢 Current Tournaments", callback_data="dash:tournaments:current")],
        [InlineKeyboardButton("🏁 Past Tournaments", callback_data="dash:tournaments:past:0")],
        [InlineKeyboardButton("🕘 Recent Standings", callback_data="dash:recentstandings:0")],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(
        query,
        "🏆 <b>TOURNAMENTS</b>\n\n"
        "Browse active tournaments or review completed tournament history.",
        keyboard,
    )


async def _show_leaderboards_menu(query, group_id):
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🏅 Career leaderboard", callback_data="dash:career"),
        ],
        [
            InlineKeyboardButton(
                "🏆 Tournament leaderboard",
                callback_data="dash:tournamentstandings",
            ),
        ],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(
        query,
        "🏅 <b>LEADERBOARDS</b>\n\n"
        "Choose career rankings or a tournament leaderboard.",
        keyboard,
    )


def _format_duo_awards(entries):
    medals = ["🥇", "🥈", "🥉"]
    if not entries:
        return "<i>No qualifying partnerships yet.</i>"

    output = []
    for rank, item in enumerate(entries[:3]):
        pair = item.get("player_names") or item["duo"].split(" & ", 1)
        medal = medals[rank] if rank < len(medals) else f"{rank + 1}."
        win_pct = f'{item["win_pct"]:.1f}'.rstrip("0").rstrip(".") + "%"
        names = " &amp; ".join(
            html.escape(short_name(name, 18)) for name in pair
        )
        output.extend([
            f"{medal} <b>{names}</b>",
            f'{item["mp"]} matches · {item["w"]}–{item["l"]} · '
            f'{win_pct} win rate',
            f'Point diff. <b>{item["gd"]:+d}</b> · '
            f'<b>{item["gd_per_match"]:+.2f}</b> per match',
            "",
        ])

    return "\n".join(output).rstrip()


async def _show_awards(query, group_id):
    awards = get_doubles_partnership_awards(group_id, min_matches=3)

    lines = [
        "🏆 <b>PARTNERSHIP AWARDS</b>",
        "<i>Top doubles partnerships by win rate and point differential</i>",
        "",
        "🔥 <b>TOP PERFORMERS</b>",
        "",
        _format_duo_awards(awards["best"]),
        "",
        "🧱 <b>TOUGHEST MATCHUPS</b>",
        "",
        _format_duo_awards(awards["toughest"]),
        "",
        f"📊 <b>{len(awards['qualified'])}</b> qualified partnerships",
        "<i>Minimum 3 completed matches · Non-simulated tournaments</i>",
    ]

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🙋 My profile & achievements",
                callback_data="dash:myprofile",
            ),
            InlineKeyboardButton(
                "📊 Career records",
                callback_data="dash:career_records",
            ),
        ],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])

    await _edit(query, "\n".join(lines), keyboard)
async def _show_player_menu(query):
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👥 Player directory", callback_data="dash:players:0"),
            InlineKeyboardButton("🙋 My profile", callback_data="dash:myprofile"),
        ],
        [InlineKeyboardButton("🏆 Career leaderboard", callback_data="dash:career")],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(
        query,
        "👥 <b>PLAYERS & RANKINGS</b>\n\n"
        "Browse registered players, open player profiles or compare career performance.",
        keyboard,
    )


async def _show_analytics_menu(query):
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Career leaderboard", callback_data="dash:career"),
            InlineKeyboardButton("📄 Tournament reports", callback_data="dash:reports"),
        ],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(
        query,
        "📈 <b>PERFORMANCE & ANALYTICS</b>\n\n"
        "Explore career rankings and tournament reports.",
        keyboard,
    )


async def _show_tournaments(query, group_id, view="current", page=0):
    all_items = _tournaments(group_id)

    if view == "current":
        items = [x for x in all_items if x["status"] == "active"]
        title = "🟢 <b>CURRENT TOURNAMENTS</b>"
        page = 0
    else:
        items = [
            x for x in all_items
            if x["status"] in ("completed", "abandoned", "cancelled")
        ]
        title = "🏁 <b>PAST TOURNAMENTS</b>"

    page_size = 5
    pages = max(1, (len(items) + page_size - 1) // page_size)
    page = max(0, min(page, pages - 1))
    visible = items[page * page_size:(page + 1) * page_size]

    rows = []
    if not items:
        message = title + "\n\n" + (
            "No active tournaments right now. Create one from Admin."
            if view == "current" else "No past tournaments found."
        )
        if view == "current":
            rows.append([InlineKeyboardButton("⚙️ Admin panel", callback_data="dash:admin")])
    else:
        lines = [title, ""]
        for item in visible:
            code = item["tournament_code"]
            name = item["tournament_name"] or code
            lines.append(
                f"{_format_status(item['status'])} <b>{html.escape(name)}</b>\n"
                f"<code>{html.escape(code)}</code> · "
                f"{html.escape(item['format'].replace('_', ' ').title())}"
            )
            icon = "🟢" if item["status"] == "active" else "🏁"
            rows.append([InlineKeyboardButton(
                f"{icon} {name[:38]} · {code}",
                callback_data=f"dash:tournament:{code}",
            )])

        message = "\n\n".join(lines)

        if view == "past" and pages > 1:
            nav = []
            if page > 0:
                nav.append(InlineKeyboardButton(
                    "⬅️ Previous", callback_data=f"dash:tournaments:past:{page - 1}"
                ))
            nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="dash:tournamentmenu"))
            if page + 1 < pages:
                nav.append(InlineKeyboardButton(
                    "Next ➡️", callback_data=f"dash:tournaments:past:{page + 1}"
                ))
            rows.append(nav)

    rows.append([InlineKeyboardButton(
        "🏁 Past Tournaments" if view == "current" else "🟢 Current Tournaments",
        callback_data="dash:tournaments:past:0" if view == "current"
        else "dash:tournaments:current",
    )])
    rows.append([InlineKeyboardButton("⬅️ Tournament menu", callback_data="dash:tournamentmenu")])
    rows.append([InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")])

    await _edit(query, message, InlineKeyboardMarkup(rows))


def build_tournament_dashboard_view(group_id, code, user_id):
    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament:
        return (
            "Tournament not found.",
            _back_keyboard(("🏆 Tournaments", "dash:tournaments")),
        )

    completed = sum(m["status"] == "completed" for m in fixtures)
    forfeited = sum(m["status"] == "forfeited" for m in fixtures)
    abandoned = sum(m["status"] == "abandoned" for m in fixtures)
    pending = sum(m["status"] == "scheduled" for m in fixtures)

    text = (
        f"🏆 <b>{html.escape(tournament['tournament_name'] or code)}</b>\n"
        f"<code>{html.escape(code)}</code> · {_format_status(tournament['status'])}\n\n"
        f"🎮 {html.escape(tournament['format'].replace('_', ' ').title())} · "
        f"{html.escape((tournament.get('scoring_type') or 'legacy').replace('_', ' ').title())}\n"
        f"🎯 Target {tournament['points_target']} · "
        f"🏟 {tournament['court_count']} courts\n\n"
        f"📊 <b>{completed}/{len(fixtures)}</b> matches completed · "
        f"<b>{pending}</b> pending"
    )
    if forfeited or abandoned:
        text += f"\n🏳️ {forfeited} forfeited · 🏁 {abandoned} abandoned"
    if tournament.get("is_simulation"):
        text += "\n\n🧪 <b>SIMULATION — excluded from official records</b>"

    tournament_actions = [
        InlineKeyboardButton("📅 Fixtures", callback_data=f"dash:fixtures:{code}:0"),
    ]
    if tournament["status"] == "active":
        tournament_actions.append(
            InlineKeyboardButton("🎯 Enter scores", callback_data=f"dash:score:{code}")
        )
    keyboard_rows = [
        tournament_actions,
        [
            InlineKeyboardButton("🏆 Standings", callback_data=f"dash:leaderboard:{code}"),
            InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home"),
        ],
    ]

    # Keep active-match operations available to admins.
    # Simulation and deletion are managed only from the Admin panel.
    if is_admin(user_id) and tournament["status"] == "active" and pending:
        keyboard_rows.insert(-1, [InlineKeyboardButton(
            "🏳️ Forfeit a match", callback_data=f"dash:forfeitlist:{code}"
        )])
        keyboard_rows.insert(-1, [InlineKeyboardButton(
            "🏁 Abandon remaining matches", callback_data=f"dash:abandonremaining:{code}"
        )])

    keyboard = InlineKeyboardMarkup(keyboard_rows)

    return text, keyboard


async def _show_tournament(query, group_id, code):
    text, keyboard = build_tournament_dashboard_view(
        group_id, code, query.from_user.id
    )
    await _edit(query, text, keyboard)

async def _show_forfeit_matches(query, group_id, code):
    if not is_admin(query.from_user.id):
        await _edit(query, "Administrator access required.", _back_keyboard())
        return

    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament or tournament["status"] != "active":
        await _edit(
            query, "Forfeits are only available in active tournaments.",
            _back_keyboard(("🏆 Tournaments", "dash:tournaments")),
        )
        return

    pending = [m for m in fixtures if m["status"] == "scheduled"]
    if not pending:
        await _edit(
            query, "There are no scheduled matches to forfeit.",
            _back_keyboard(("🏆 Tournament", f"dash:tournament:{code}")),
        )
        return

    rows = []
    for match in pending:
        label = (
            f"M{match['match_number']} · C{match['court_number']} | "
            f"{match['team_a1']}"
            + (f" & {match['team_a2']}" if match.get("format") != "singles" else "")
            + f" vs {match['team_b1']}"
            + (f" & {match['team_b2']}" if match.get("format") != "singles" else "")
        )
        rows.append([InlineKeyboardButton(
            _telegram_button_text(f"🏳️ {label}"),
            callback_data=f"dash:forfeitside:{code}:{match['match_id']}",
        )])

    rows.append([InlineKeyboardButton(
        "⬅️ Tournament",
        callback_data=f"dash:tournament:{code}",
    )])
    await _edit(
        query,
        f"🏳️ <b>SELECT MATCH TO FORFEIT</b>\n\n"
        f"Tournament: <code>{html.escape(code)}</code>\n"
        "Only scheduled matches are shown.",
        InlineKeyboardMarkup(rows),
    )


async def _show_forfeit_sides(query, group_id, code, match_id):
    if not is_admin(query.from_user.id):
        await _edit(query, "Administrator access required.", _back_keyboard())
        return

    tournament, fixtures = get_fixtures(group_id, code)
    match = next((m for m in fixtures if str(m["match_id"]) == str(match_id)), None)
    if not tournament or tournament["status"] != "active" or not match:
        await _edit(query, "Tournament or match not found.", _back_keyboard())
        return
    if match["status"] != "scheduled":
        await _edit(query, "This match is no longer pending.", _back_keyboard(
            ("🏆 Tournament", f"dash:tournament:{code}")
        ))
        return

    side_a = html.escape(str(match["team_a1"]))
    side_b = html.escape(str(match["team_b1"]))
    if match.get("format") != "singles":
        side_a += " &amp; " + html.escape(str(match["team_a2"]))
        side_b += " &amp; " + html.escape(str(match["team_b2"]))

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🏳️ Side A forfeits",
            callback_data=f"dash:forfeitconfirm:{code}:{match_id}:A",
        )],
        [InlineKeyboardButton(
            "🏳️ Side B forfeits",
            callback_data=f"dash:forfeitconfirm:{code}:{match_id}:B",
        )],
        [InlineKeyboardButton(
            "⬅️ Match list",
            callback_data=f"dash:forfeitlist:{code}",
        )],
    ])
    await _edit(
        query,
        f"🏳️ <b>WHO IS FORFEITING?</b>\n\n"
        f"<b>Match {match['match_number']} · Court {match['court_number']}</b>\n"
        f"Side A: {side_a}\n"
        f"Side B: {side_b}\n\n"
        "Choose the side that is unable to play.",
        keyboard,
    )


async def _confirm_dashboard_forfeit(query, group_id, code, match_id, side):
    if not is_admin(query.from_user.id):
        await _edit(query, "Administrator access required.", _back_keyboard())
        return
    if side not in ("A", "B"):
        await _edit(query, "Invalid forfeiting side.", _back_keyboard())
        return

    tournament, fixtures = get_fixtures(group_id, code)
    match = next((m for m in fixtures if str(m["match_id"]) == str(match_id)), None)
    if not tournament or tournament["status"] != "active" or not match:
        await _edit(query, "Tournament or match not found.", _back_keyboard())
        return
    if match["status"] != "scheduled":
        await _edit(query, "This match is no longer pending.", _back_keyboard())
        return

    forfeiting = (
        match["team_a1"] if side == "A" else match["team_b1"]
    )
    winning = (
        match["team_b1"] if side == "A" else match["team_a1"]
    )
    if match.get("format") != "singles":
        forfeiting += " & " + (match["team_a2"] if side == "A" else match["team_b2"])
        winning += " & " + (match["team_b2"] if side == "A" else match["team_a2"])

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "✅ Confirm forfeit",
            callback_data=f"dash:forfeitapply:{code}:{match_id}:{side}",
        )],
        [InlineKeyboardButton(
            "↩️ Choose side again",
            callback_data=f"dash:forfeitside:{code}:{match_id}",
        )],
        [InlineKeyboardButton(
            "Cancel",
            callback_data=f"dash:forfeitlist:{code}",
        )],
    ])
    await _edit(
        query,
        "⚠️ <b>CONFIRM MATCH FORFEIT</b>\n\n"
        f"Match: <b>{match['match_number']}</b>\n"
        f"Forfeiting side: <b>{html.escape(forfeiting)}</b>\n"
        f"Winner: <b>{html.escape(winning)}</b>\n\n"
        "No score or points will be invented. The result will count as a win/loss.",
        keyboard,
    )


async def _apply_dashboard_forfeit(query, group_id, code, match_id, side):
    if not is_admin(query.from_user.id):
        await _edit(query, "Administrator access required.", _back_keyboard())
        return

    tournament, fixtures = get_fixtures(group_id, code)
    match = next((m for m in fixtures if str(m["match_id"]) == str(match_id)), None)
    if not tournament or tournament["status"] != "active" or not match:
        await _edit(query, "Tournament or match not found.", _back_keyboard())
        return
    if match["status"] != "scheduled":
        await _edit(query, "This match is no longer pending.", _back_keyboard())
        return

    result = record_forfeit(
        group_id,
        code,
        match["match_number"],
        side,
        submitted_by=query.from_user.id,
    )
    forfeiting = (
        match["team_a1"] if side == "A" else match["team_b1"]
    )
    winning = (
        match["team_b1"] if side == "A" else match["team_a1"]
    )
    if match.get("format") != "singles":
        forfeiting += " & " + (match["team_a2"] if side == "A" else match["team_b2"])
        winning += " & " + (match["team_b2"] if side == "A" else match["team_a2"])

    status = (
        "🏁 All matches are resolved; the tournament is complete."
        if result["completed"] else
        "The tournament remains active."
    )
    await _edit(
        query,
        "🏳️ <b>FORFEIT RECORDED</b>\n\n"
        f"Tournament: <code>{html.escape(code)}</code>\n"
        f"Match: <b>{match['match_number']}</b>\n"
        f"Forfeiting side: <b>{html.escape(forfeiting)}</b>\n"
        f"Winner: <b>{html.escape(winning)}</b>\n\n"
        "No score or points were recorded.\n"
        f"{status}",
        _back_keyboard(
            ("📅 Fixtures", f"dash:fixtures:{code}:0"),
            ("🏆 Tournament", f"dash:tournament:{code}"),
        ),
    )




DASHBOARD_BULK_ABANDON_KEY = "dashboard_bulk_abandon_draft"


def _owns_bulk_abandon_draft(query, draft):
    return bool(
        draft
        and query.message
        and query.from_user.id == draft["user_id"]
        and query.message.message_id == draft.get("message_id")
    )


async def _show_bulk_abandon_confirmation(query, context, group_id, code):
    if not is_admin(query.from_user.id):
        await _edit(query, "Administrator access required.", _back_keyboard())
        return

    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament or tournament["status"] != "active":
        await _edit(query, "Abandonment requires an active tournament.", _back_keyboard())
        return

    pending = [m for m in fixtures if m["status"] == "scheduled"]
    if not pending:
        await _edit(query, "There are no remaining scheduled matches.", _back_keyboard())
        return

    draft = {
        "user_id": query.from_user.id,
        "group_id": group_id,
        "code": code,
        "pending_count": len(pending),
        "message_id": query.message.message_id,
    }
    context.user_data[DASHBOARD_BULK_ABANDON_KEY] = draft

    await _edit(
        query,
        "🏁 <b>ABANDON REMAINING MATCHES?</b>\n\n"
        f"Tournament: <code>{html.escape(code)}</code>\n"
        f"Pending fixtures: <b>{len(pending)}</b>\n\n"
        "All remaining scheduled fixtures will be marked <b>Abandoned</b>.\n\n"
        "• No winner or loser will be recorded.\n"
        "• No match wins, losses or points will be awarded.\n"
        "• Existing completed results will remain unchanged.\n"
        "• The tournament will be marked abandoned.\n• No champion or runner-up will be declared.\n\n"
        "<b>This action cannot be undone from the dashboard.</b>",
        InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "🏁 Confirm abandonment",
                callback_data=f"dash:abandonconfirm:{code}",
            )],
            [InlineKeyboardButton(
                "Cancel",
                callback_data=f"dash:tournament:{code}",
            )],
        ]),
    )
    draft["message_id"] = query.message.message_id


async def _apply_bulk_abandonment(query, context, group_id, code):
    draft = context.user_data.get(DASHBOARD_BULK_ABANDON_KEY)

    if not _owns_bulk_abandon_draft(query, draft):
        return
    if group_id != draft["group_id"] or code != draft["code"]:
        return
    if not is_admin(query.from_user.id):
        await _edit(query, "Administrator access required.", _back_keyboard())
        return

    tournament, fixtures = get_fixtures(group_id, code)
    pending = [m for m in fixtures if m["status"] == "scheduled"]

    if (
        not tournament
        or tournament["status"] != "active"
        or len(pending) != draft["pending_count"]
    ):
        context.user_data.pop(DASHBOARD_BULK_ABANDON_KEY, None)
        await _edit(
            query,
            "⚠️ The tournament or its pending fixtures changed. "
            "Please refresh and try again.",
            _back_keyboard(("🏆 Tournament", f"dash:tournament:{code}")),
        )
        return

    try:
        result = abandon_remaining_matches(
            group_id=group_id,
            code=code,
            submitted_by=query.from_user.id,
            reason="Tournament session ended",
        )
    except (ValueError, TypeError) as exc:
        context.user_data.pop(DASHBOARD_BULK_ABANDON_KEY, None)
        await _edit(
            query,
            f"❌ <b>No fixtures were abandoned.</b>\n\n{html.escape(str(exc))}",
            _back_keyboard(("🏆 Tournament", f"dash:tournament:{code}")),
        )
        return

    context.user_data.pop(DASHBOARD_BULK_ABANDON_KEY, None)

    await _edit(
        query,
        "🏁 <b>REMAINING MATCHES ABANDONED</b>\n\n"
        f"Tournament: <code>{html.escape(code)}</code>\n"
        f"Fixtures abandoned: <b>{result['abandoned_count']}</b>\n\n"
        "No wins, losses or points were awarded for these fixtures.\n"
        "The tournament is now abandoned.\nNo champion or runner-up has been declared.",
        _back_keyboard(
            ("📅 Fixtures", f"dash:fixtures:{code}:0"),
            ("🏆 Tournament", f"dash:tournament:{code}"),
        ),
    )


async def _show_fixtures(query, group_id, code, page=0):
    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament:
        await _edit(
            query,
            "Tournament not found.",
            _back_keyboard(("🏆 Tournaments", "dash:tournaments")),
        )
        return

    pages = max(1, math.ceil(len(fixtures) / PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    subset = fixtures[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]

    blocks = [
        format_court_match(match)
        for match in subset
    ]

    text = (
        "🏓 <b>FIXTURES</b>\n"
        f"TOURNAMENT SCHEDULE · PAGE {page + 1}/{pages}"
    )

    if blocks:
        text += "\n\n" + "\n\n".join(blocks)
    else:
        text += "\n\nNo fixtures found."

    nav = []
    if page:
        nav.append(
            InlineKeyboardButton(
                "⬅️ Previous",
                callback_data=f"dash:fixtures:{code}:{page-1}",
            )
        )
    if page + 1 < pages:
        nav.append(
            InlineKeyboardButton(
                "Next ➡️",
                callback_data=f"dash:fixtures:{code}:{page+1}",
            )
        )

    rows = [nav] if nav else []

    for match in subset:
        if match["status"] == "scheduled":
            rows.append([_score_match_button(code, match)])

    rows += [
        [InlineKeyboardButton("🏆 Tournament", callback_data=f"dash:tournament:{code}")],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ]

    await _edit(query, text, InlineKeyboardMarkup(rows))

DASHBOARD_SCORE_NAV_KEY = "dashboard_score_navigation"


def _score_navigation_key(group_id, code):
    return f"{group_id}:{code}"


def _next_pending_score_match(pending, fixtures, current_match_id):
    if not pending:
        return None

    current_index = next(
        (i for i, m in enumerate(fixtures)
         if str(m["match_id"]) == str(current_match_id)),
        None,
    )
    if current_index is None:
        return pending[0]

    for match in fixtures[current_index + 1:]:
        if match["status"] == "scheduled":
            return match

    return pending[0]


def _previous_pending_score_match(pending, fixtures, current_match_id):
    """Find the previous scheduled fixture, wrapping around."""
    if not pending:
        return None

    current_index = next(
        (i for i, m in enumerate(fixtures)
         if str(m["match_id"]) == str(current_match_id)),
        None,
    )
    if current_index is None:
        return pending[-1]

    for match in reversed(fixtures[:current_index]):
        if match["status"] == "scheduled":
            return match

    return pending[-1]


def _score_match_button(code, match):
    team_a = str(match["team_a1"])
    team_b = str(match["team_b1"])
    if match.get("format") != "singles":
        team_a += " & " + str(match["team_a2"])
        team_b += " & " + str(match["team_b2"])
    label = _telegram_button_text(
        f"M{match['match_number']} · C{match['court_number']} · "
        f"{team_a} vs {team_b}"
    )
    return InlineKeyboardButton(
        label,
        callback_data=f"dash:scoremanual:{code}:{match['match_id']}",
    )


async def _show_score_mode_choice(query, group_id, code, match_id):
    if not can_submit_score(group_id, query.from_user.id):
        await _edit(
            query,
            "🔒 Score entry is available to active registered players "
            "and administrators only. Use /join to register.",
            _back_keyboard(),
        )
        return

    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament or tournament["status"] != "active":
        await _edit(query, "This tournament is not active.", _back_keyboard())
        return

    match = next(
        (item for item in fixtures if str(item["match_id"]) == str(match_id)),
        None,
    )
    if not match:
        await _edit(query, "Match not found.", _back_keyboard())
        return
    if match["status"] != "scheduled":
        await _edit(query, "This match already has a result.", _back_keyboard())
        return

    await _edit(
        query,
        "🎾 <b>SCORE ENTRY</b>\n\n"
        f"{format_court_match(match)}\n\n"
        "Choose how to enter the score:",
        InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "✍️ Enter final score",
                callback_data=f"dash:scoremanual:{code}:{match['match_id']}",
            )],
            [
                InlineKeyboardButton(
                    "▶️ Live score",
                    callback_data=f"live:start:{match['match_id']}",
                ),
                InlineKeyboardButton(
                    "👥 Team by team",
                    callback_data=f"dash:scoreteam:{code}:{match['match_id']}",
                ),
            ],
            [InlineKeyboardButton(
                "⬅️ Back to Fixtures",
                callback_data=f"dash:fixtures:{code}:0",
            )],
        ]),
    )


async def _show_score_matches(query, group_id, code, context):
    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament:
        await _edit(query, "Tournament not found.", _back_keyboard())
        return
    if tournament["status"] != "active":
        await _edit(query, "This tournament is not active.", _back_keyboard())
        return

    pending = [m for m in fixtures if m["status"] == "scheduled"]
    if not pending:
        await _edit(
            query,
            f"🎯 <b>SCORING · {html.escape(code)}</b>\n\n"
            "There are no pending matches.",
            _back_keyboard(("🏆 Tournament", f"dash:tournament:{code}")),
        )
        return

    navigation = context.user_data.setdefault(DASHBOARD_SCORE_NAV_KEY, {})
    nav_key = _score_navigation_key(group_id, code)
    current_id = navigation.get(nav_key)
    suggested = next(
        (m for m in pending if str(m["match_id"]) == str(current_id)),
        None,
    )
    if suggested is None:
        suggested = _next_pending_score_match(pending, fixtures, current_id)
        navigation[nav_key] = suggested["match_id"]

    lines = [
        f"🎯 <b>ENTER SCORES · {html.escape(code)}</b>",
        f"{len(pending)} pending · Final score entry",
        "",
        "⭐ <b>SUGGESTED NEXT MATCH</b>",
        format_court_match(suggested),
        "",
        "Tap the match, reply with both scores, then confirm.",
    ]
    rows = [
        [_score_match_button(code, suggested)],
        [
            InlineKeyboardButton(
                "▶️ Live / team scoring",
                callback_data=f"dash:scorematch:{code}:{suggested['match_id']}",
            ),
            InlineKeyboardButton(
                "📋 All pending",
                callback_data=f"dash:scorechoose:{code}",
            ),
        ],
        [
            InlineKeyboardButton(
                "⬅️ Previous Match",
                callback_data=f"dash:scoreprev:{code}",
            ),
            InlineKeyboardButton(
                "Next Match ➡️",
                callback_data=f"dash:scoremove:{code}",
            ),
        ],
        [InlineKeyboardButton(
            "🏆 Tournament",
            callback_data=f"dash:tournament:{code}",
        )],
    ]
    await _edit(query, "\n".join(lines), InlineKeyboardMarkup(rows))


async def _show_score_match_choices(query, group_id, code):
    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament or tournament["status"] != "active":
        await _edit(query, "This tournament is not active.", _back_keyboard())
        return

    pending = [m for m in fixtures if m["status"] == "scheduled"]
    if not pending:
        await _edit(query, "There are no pending matches.", _back_keyboard())
        return

    rows = [[_score_match_button(code, match)] for match in pending]
    rows.append([InlineKeyboardButton(
        "⬅️ Back to Suggested Match",
        callback_data=f"dash:score:{code}",
    )])
    await _edit(
        query,
        f"📋 <b>CHOOSE ANY PENDING MATCH · {html.escape(code)}</b>\n\n"
        f"{len(pending)} match(es) available. Skipped matches remain here.",
        InlineKeyboardMarkup(rows),
    )

def _parse_dashboard_score(value):
    match = re.fullmatch(r"\s*(\d+)\s*(?:-|:|\s)\s*(\d+)\s*", value or "")
    if not match:
        raise ValueError("Enter two final scores, for example: 15 10 or 15-10.")
    return int(match.group(1)), int(match.group(2))


DASHBOARD_SCORE_KEY = "dashboard_score_draft"


async def _send_score_entry_prompt(
    message, context, user_id, group_id, code, match, mode="manual"
):
    navigation = context.user_data.setdefault(DASHBOARD_SCORE_NAV_KEY, {})
    navigation[_score_navigation_key(group_id, code)] = match["match_id"]

    display = format_court_match(match)
    side_a = str(match["team_a1"])
    side_b = str(match["team_b1"])
    if match.get("team_a2"):
        side_a += " & " + str(match["team_a2"])
    if match.get("team_b2"):
        side_b += " & " + str(match["team_b2"])

    if mode == "team":
        prompt_text = (
            "🎯 <b>TEAM A · SCORE ENTRY</b>\n\n"
            f"🔵 <b>{html.escape(side_a)}</b>\n\n"
            "Enter your team's score (one number)."
        )
        placeholder = "Team A score"
    else:
        prompt_text = (
            "🎯 <b>ENTER FINAL SCORE</b>\n\n"
            f"<b>{html.escape(code)} · Match {match['match_number']}</b>\n"
            f"{display}\n\n"
            "Reply to this message with side A's score followed by side B's.\n"
            "Examples: <code>15 10</code> or <code>15-10</code>\n\n"
            "Nothing is recorded until you confirm."
        )
        placeholder = "Example: 15 10"

    prompt = await message.reply_text(
        prompt_text,
        parse_mode="HTML",
        reply_markup=ForceReply(
            selective=False,
            input_field_placeholder=placeholder,
        ),
    )

    context.user_data[DASHBOARD_SCORE_KEY] = {
        "user_id": user_id,
        "group_id": group_id,
        "code": code,
        "match_id": match["match_id"],
        "match_number": match["match_number"],
        "court_number": match["court_number"],
        "match_display": display,
        "side_a_name": side_a,
        "side_b_name": side_b,
        "prompt_message_id": prompt.message_id,
        "chat_id": prompt.chat_id,
        "mode": mode,
        "step": "team_a" if mode == "team" else "manual",
    }


def _parse_dashboard_single_score(value):
    if not re.fullmatch(r"\s*\d+\s*", value or ""):
        raise ValueError("Enter one score as a whole number, for example: 15.")
    return int(value.strip())


async def _begin_score_entry(query, context, group_id, code, match_id, mode="manual"):
    if not can_submit_score(group_id, query.from_user.id):
        await _edit(
            query,
            "🔒 Score entry is available to active registered players and administrators only. Use /join to register.",
            _back_keyboard(),
        )
        return

    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament:
        await _edit(query, "Tournament not found.", _back_keyboard())
        return
    if tournament["status"] != "active":
        await _edit(query, "This tournament is not active.", _back_keyboard())
        return

    match = next(
        (item for item in fixtures if str(item["match_id"]) == str(match_id)),
        None,
    )
    if not match:
        await _edit(query, "Match not found.", _back_keyboard())
        return
    if match["status"] != "scheduled":
        await _edit(query, "This match already has a result.", _back_keyboard())
        return

    await _send_score_entry_prompt(
        query.message,
        context,
        query.from_user.id,
        group_id,
        code,
        match,
        mode=mode,
    )


async def dashboard_score_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    user = update.effective_user
    draft = context.user_data.get(DASHBOARD_SCORE_KEY)

    if not message or not user or not draft or not message.reply_to_message:
        return
    if user.id != draft["user_id"]:
        return
    if (
        message.chat_id != draft["chat_id"]
        or message.reply_to_message.message_id != draft["prompt_message_id"]
    ):
        return

    if not can_submit_score(draft["group_id"], user.id):
        context.user_data.pop(DASHBOARD_SCORE_KEY, None)
        await message.reply_text(
            "🔒 Your score-entry permission is no longer active. "
            "An active registered player or administrator must submit the score."
        )
        return

    if draft.get("mode") == "team":
        step = draft.get("step")

        try:
            score = _parse_dashboard_single_score(message.text)
        except ValueError as exc:
            team = "A" if step == "team_a" else "B"
            await message.reply_text(
                f"❌ {html.escape(str(exc))}\n"
                f"Reply with Team {team}'s score as one number.",
                parse_mode="HTML",
            )
            return

        if step == "team_a":
            draft["score_a"] = score
            draft["step"] = "team_b"

            prompt = await message.reply_text(
                "🎯 <b>TEAM B · SCORE ENTRY</b>\n\n"
                f"🔴 <b>{html.escape(draft['side_b_name'])}</b>\n\n"
                "Enter your team's score (one number).",
                parse_mode="HTML",
                reply_markup=ForceReply(
                    selective=False,
                    input_field_placeholder="Team B score",
                ),
            )
            draft["prompt_message_id"] = prompt.message_id
            draft["chat_id"] = prompt.chat_id
            return

        if step != "team_b":
            return

        score_a = draft["score_a"]
        score_b = score
    else:
        try:
            score_a, score_b = _parse_dashboard_score(message.text)
        except ValueError as exc:
            await message.reply_text(
                f"❌ {html.escape(str(exc))}\n"
                "Reply to the score prompt with two numbers.",
                parse_mode="HTML",
            )
            return

    draft["score_a"] = score_a
    draft["score_b"] = score_b

    confirmation = await message.reply_text(
        "⚠️ <b>CONFIRM RESULT</b>\n\n"
        f"📍 <b>MATCH {int(draft['match_number']):02d}</b>\n"
        f"🔵 <b>{html.escape(draft['side_a_name'])}: {score_a}</b>\n"
        f"🔴 <b>{html.escape(draft['side_b_name'])}: {score_b}</b>\n\n"
        "Record this final score?",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Confirm result", callback_data="dash:scoreconfirm"),
                InlineKeyboardButton("✏️ Re-enter", callback_data="dash:scoreedit"),
            ],
            [InlineKeyboardButton("Cancel", callback_data="dash:scorecancel")],
        ]),
    )
    draft["confirmation_message_id"] = confirmation.message_id


def _owns_dashboard_score_draft(query, draft):
    return bool(
        draft
        and query.message
        and query.from_user.id == draft["user_id"]
        and query.message.message_id == draft.get("confirmation_message_id")
    )


async def _confirm_dashboard_score(query, context, group_id):
    draft = context.user_data.get(DASHBOARD_SCORE_KEY)
    # Never edit a shared confirmation message for another user's callback.
    if not _owns_dashboard_score_draft(query, draft):
        return
    if group_id != draft["group_id"]:
        return

    if not can_submit_score(draft["group_id"], query.from_user.id):
        context.user_data.pop(DASHBOARD_SCORE_KEY, None)
        await _edit(
            query,
            "🔒 You are no longer authorized to submit this score. "
            "An active registered player or administrator must confirm it.",
            _back_keyboard(),
        )
        return

    try:
        result = record_score(
            group_id=draft["group_id"],
            score_a=draft["score_a"],
            score_b=draft["score_b"],
            submitted_by=draft["user_id"],
            code=draft["code"],
            match_id=draft["match_id"],
        )
    except (ValueError, TypeError) as exc:
        await _edit(
            query,
            f"❌ <b>Score not recorded</b>\n\n{html.escape(str(exc))}\n\n"
            "You can enter the score again or cancel.",
            InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✏️ Re-enter score", callback_data="dash:scoreedit"),
                    InlineKeyboardButton("Cancel", callback_data="dash:scorecancel"),
                ]
            ]),
        )
        return

    tournament, fixtures = get_fixtures(
        draft["group_id"], draft["code"]
    )
    pending = [
        m for m in fixtures
        if m["status"] == "scheduled"
    ] if tournament else []

    navigation = context.user_data.setdefault(
        DASHBOARD_SCORE_NAV_KEY, {}
    )
    nav_key = _score_navigation_key(
        draft["group_id"], draft["code"]
    )
    next_match = _next_pending_score_match(
        pending, fixtures, draft["match_id"]
    )

    if next_match:
        navigation[nav_key] = next_match["match_id"]
    else:
        navigation.pop(nav_key, None)

    context.user_data.pop(DASHBOARD_SCORE_KEY, None)
    await _edit(
        query,
        "✅ <b>Score recorded successfully.</b>\n\n"
        "The result and standings have been updated. You can select the next match.",
        InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "🎯 Next pending match",
                callback_data=f"dash:score:{draft['code']}",
            )],
            [InlineKeyboardButton(
                "🏆 Tournament dashboard",
                callback_data=f"dash:tournament:{draft['code']}",
            )],
        ]),
    )
    try:
        await publish_result(query.message, result, draft["group_id"], context.bot)
    except Exception:
        logger.exception("Dashboard score saved but result publication failed")
        await query.message.reply_text(
            "⚠️ The score was saved, but the result announcement could not be sent. "
            "Use /leaderboard or /summary to view the updated result."
        )


def get_dashboard_score_input_handler():
    return MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        dashboard_score_input,
    )


async def _show_recent_standings_list(query, group_id, page=0):
    tournaments = [
        item for item in _tournaments(group_id)
        if item["status"] in ("completed", "abandoned")
        and not item.get("is_simulation")
    ]

    page_size = 5
    pages = max(1, (len(tournaments) + page_size - 1) // page_size)
    page = max(0, min(page, pages - 1))
    visible = tournaments[page * page_size:(page + 1) * page_size]

    rows = []
    lines = ["🕘 <b>RECENT TOURNAMENTS</b>", ""]

    if not tournaments:
        lines.append("No completed tournament standings are available yet.")
    else:
        for offset, item in enumerate(visible, start=page * page_size):
            code = item["tournament_code"]
            name = item["tournament_name"] or code
            date = str(item.get("created_at") or "")[:10]
            lines.append(
                f"🏆 <b>{html.escape(name)}</b>\n"
                f"📅 {html.escape(date)} · "
                f"{html.escape(item['format'].replace('_', ' ').title())}"
            )
            rows.append([InlineKeyboardButton(
                f"📊 {name[:32]} · {code}",
                callback_data=f"dash:recentstandings:{offset}",
            )])

    if pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(
                "⬅️ Newer",
                callback_data=f"dash:recentlist:{page - 1}",
            ))
        nav.append(InlineKeyboardButton(
            f"{page + 1}/{pages}",
            callback_data="dash:tournamentmenu",
        ))
        if page + 1 < pages:
            nav.append(InlineKeyboardButton(
                "Older ➡️",
                callback_data=f"dash:recentlist:{page + 1}",
            ))
        rows.append(nav)

    rows.append([InlineKeyboardButton(
        "⬅️ Tournament menu", callback_data="dash:tournamentmenu"
    )])
    rows.append([InlineKeyboardButton(
        "🏠 Dashboard", callback_data="dash:home"
    )])

    await _edit(query, "\n\n".join(lines), InlineKeyboardMarkup(rows))


async def _show_recent_standings(query, group_id, index=0):
    tournaments = [
        item for item in _tournaments(group_id)
        if item["status"] in ("completed", "abandoned")
        and not item.get("is_simulation")
    ]

    if not tournaments:
        await _edit(
            query,
            "🕘 <b>RECENT STANDINGS</b>\n\n"
            "No completed tournament standings are available yet.",
            _back_keyboard(("🏆 Tournaments", "dash:tournaments")),
        )
        return

    index = max(0, min(index, len(tournaments) - 1))
    tournament = tournaments[index]
    code = tournament["tournament_code"]
    leaderboard = get_leaderboard(group_id, code)

    is_team = tournament["format"] == "fixed_doubles"
    heading = "TEAM" if is_team else "PLAYER"
    name = html.escape(tournament["tournament_name"] or code)
    date = html.escape(str(tournament.get("created_at") or "")[:10])
    tournament_format = html.escape(
        tournament["format"].replace("_", " ").title()
    )
    status = _format_status(tournament["status"])

    table = leaderboard_table(
        leaderboard, "Team" if is_team else "Player"
    )

    text = (
        f"🕘 <b>RECENT STANDINGS · {index + 1}/{len(tournaments)}</b>\n\n"
        f"🏆 <b>{name}</b>\n"
        f"📅 {date} · <code>{html.escape(code)}</code>\n"
        f"{tournament_format} · {status}\n\n"
        f"<b>{heading} RANKINGS</b>\n\n"
        f"{table}"
    )

    navigation = []
    if index > 0:
        navigation.append(InlineKeyboardButton(
            "⬅️ Newer",
            callback_data=f"dash:recentstandings:{index - 1}",
        ))
    if index < len(tournaments) - 1:
        navigation.append(InlineKeyboardButton(
            "Older ➡️",
            callback_data=f"dash:recentstandings:{index + 1}",
        ))

    rows = []
    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton(
        "🏆 Tournament details",
        callback_data=f"dash:tournament:{code}",
    )])
    rows.append([InlineKeyboardButton(
        "🏠 Dashboard", callback_data="dash:home"
    )])

    await _edit(query, text, InlineKeyboardMarkup(rows))


async def _show_leaderboard(query, group_id, code):
    tournament, _ = get_fixtures(group_id, code)
    if not tournament:
        await _edit(query, "Tournament not found.", _back_keyboard())
        return
    leaderboard = get_leaderboard(group_id, code)
    is_team = tournament["format"] == "fixed_doubles"
    heading = "TEAM" if is_team else "PLAYER"
    text = (
        f"🏆 <b>{heading} STANDINGS · {html.escape(code)}</b>\n\n"
        + leaderboard_table(leaderboard, "Team" if is_team else "Player")
    )
    await _edit(query, text, _back_keyboard(
        ("📅 Fixtures", f"dash:fixtures:{code}:0"),
        ("🏆 Tournament", f"dash:tournament:{code}"),
    ))


async def _show_players(query, group_id, page=0):
    players = list_players(group_id)
    if not players:
        await _edit(query, "👥 <b>PLAYERS</b>\n\nNo active players registered.", _back_keyboard())
        return

    records = get_tournament_records(group_id)
    players.sort(key=lambda p: (
        -records.get(p["player_id"], {}).get("championships", 0),
        -records.get(p["player_id"], {}).get("runner_up", 0),
        -records.get(p["player_id"], {}).get("third_place", 0),
        p["display_name"].casefold(),
    ))

    pages = max(1, math.ceil(len(players) / 10))
    page = max(0, min(page, pages - 1))
    subset = players[page * 10:(page + 1) * 10]
    medal_rows = [[
        p["display_name"],
        str(records.get(p["player_id"], {}).get("championships", 0)),
        str(records.get(p["player_id"], {}).get("runner_up", 0)),
        str(records.get(p["player_id"], {}).get("third_place", 0)),
    ] for p in subset]
    medal_table = _player_stats_table(
        ["Player", "🥇", "🥈", "🥉"], medal_rows
    )

    rows = [[InlineKeyboardButton(
        f"👤 {p['display_name'][:48]}",
        callback_data=f"dash:player:{p['player_id']}",
    )] for p in subset]
    nav = []
    if page:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"dash:players:{page-1}"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"dash:players:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")])
    await _edit(
        query,
        f"👥 <b>REGISTERED PLAYERS</b>\n"
        f"Page {page+1}/{pages} · {len(players)} active players\n\n"
        f"🏅 <b>MEDAL TALLY</b>\n{medal_table}\n\n"
        "Select a player below.",
        InlineKeyboardMarkup(rows),
    )

async def _show_player(query, group_id, player_id):
    with connect() as db:
        player = db.execute("""
            SELECT player_id, display_name, is_active
            FROM players WHERE player_id=? AND group_id=?
        """, (player_id, group_id)).fetchone()
    if not player:
        await _edit(
            query, "Player not found.",
            _back_keyboard(("👥 Players", "dash:players:0")),
        )
        return

    stats = next(
        (
            p for p in get_career_stats(group_id, include_inactive=True)
            if p["player"] == player["display_name"]
        ),
        None,
    )
    history = get_player_match_history(group_id, player_id)
    record = get_tournament_records(group_id).get(
        player_id,
        {
            "tournaments_played": 0,
            "championships": 0,
            "runner_up": 0,
            "third_place": 0,
            "championship_rate": 0.0,
        },
    )

    lines = [
        f"👤 <b>{html.escape(player['display_name'])}</b>",
        f"<i>{'Active player' if player['is_active'] else 'Inactive player'}</i>",
        "",
    ]

    if stats:
        form = "".join(
            "🟢" if item["result"] == "W" else "🔴"
            for item in history[-5:]
        ) or "—"
        lines.extend([
            "<b>CAREER PERFORMANCE</b>",
            f"<b>{stats['win_pct']:.1f}%</b> win rate · "
            f"<b>{stats['mp']}</b> matches",
            f"{stats['w']} wins · {stats['l']} losses",
            f"Points {stats['pf']}–{stats['pa']} · "
            f"PD <b>{stats['gd']:+d}</b>",
            f"Recent form: {form}",
            "",
            "<b>TOURNAMENT PODIUMS</b>",
            f"🥇 {record['championships']} titles · "
            f"🥈 {record['runner_up']} runner-up · "
            f"🥉 {record['third_place']} third-place",
            f"{record['tournaments_played']} tournaments · "
            f"{record['championship_rate']:.1f}% title rate",
            "",
            "<b>FORMAT RECORD</b>",
        ])
        for fmt, label in (
            ("singles", "Singles"),
            ("fixed_doubles", "Fixed Doubles"),
            ("americano_doubles", "Americano"),
        ):
            item = stats["formats"][fmt]
            lines.append(
                f"• {label}: {item['mp']} MP · "
                f"{item['w']}W–{item['l']}L"
            )
    else:
        lines.append("<i>No completed match statistics yet.</i>")

    lines.extend([
        "",
        f"<b>RECENT MATCHES</b> · {min(5, len(history))} of {len(history)}",
    ])
    if history:
        for item in history[-5:][::-1]:
            lines.append(
                f"{'🟢' if item['result'] == 'W' else '🔴'} "
                f"<b>{item['scored']}–{item['conceded']}</b> · "
                f"{html.escape(item['tournament_code'])} "
                f"· Match {item['match_number']}"
            )
    else:
        lines.append("<i>No completed matches yet.</i>")

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🤝 Partnerships",
                callback_data=f"dash:partnerstats:{player_id}",
            ),
            InlineKeyboardButton(
                "⚔️ Opponents",
                callback_data=f"dash:opponentstats:{player_id}",
            ),
        ],
        [InlineKeyboardButton(
            "🕒 Full match history",
            callback_data=f"dash:matchhistory:{player_id}:0",
        )],
        [InlineKeyboardButton(
            "🏅 My Achievements",
            callback_data=f"dash:achievements:{player_id}:all:0",
        )],
        [InlineKeyboardButton("👥 Player directory", callback_data="dash:players:0")],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(query, "\n".join(lines), keyboard)


ACHIEVEMENT_CATEGORIES = {
    "all": ("All", None),
    "individual": ("Individual streaks", {"winning_streak_record"}),
    "partnerships": ("Partnership streaks", {"partnership_streak_record"}),
}


async def _show_player_achievements(
    query, group_id, player_id, category="all", page=0
):
    category = category if category in ACHIEVEMENT_CATEGORIES else "all"

    with connect() as db:
        player = db.execute("""
            SELECT player_id, display_name
            FROM players
            WHERE player_id=? AND group_id=?
        """, (player_id, group_id)).fetchone()

        if not player:
            await _edit(
                query, "Player not found.",
                _back_keyboard(("👥 Players", "dash:players:0")),
            )
            return

        awards = db.execute("""
            SELECT a.achievement_type, a.title, a.description,
                   a.earned_at, a.partner_id, t.tournament_code
            FROM achievement_awards a
            LEFT JOIN tournaments t ON t.tournament_id=a.tournament_id
            WHERE a.group_id=?
              AND (a.player_id=? OR a.partner_id=?)
              AND a.achievement_type IN (
                  'winning_streak_record', 'partnership_streak_record'
              )
            ORDER BY a.earned_at DESC, a.award_id DESC
        """, (group_id, player_id, player_id)).fetchall()

    awards = [dict(row) for row in awards]
    category_counts = {
        key: sum(
            1 for award in awards
            if types is None or award["achievement_type"] in types
        )
        for key, (_, types) in ACHIEVEMENT_CATEGORIES.items()
    }

    label, selected_types = ACHIEVEMENT_CATEGORIES[category]
    if selected_types is not None:
        awards = [
            award for award in awards
            if award["achievement_type"] in selected_types
        ]

    page_size = 5
    pages = max(1, math.ceil(len(awards) / page_size))
    page = max(0, min(page, pages - 1))
    subset = awards[page * page_size:(page + 1) * page_size]

    total_count = category_counts["all"]

    lines = [
        f"🏅 <b>ACHIEVEMENTS · {html.escape(player['display_name'])}</b>",
        "",
        f"🌟 <b>{total_count} achievements unlocked</b>",
        f"📂 {html.escape(label)} · {len(awards)} awards",
        f"📄 Page {page + 1} of {pages}",
        "",
        "━━━━━━━━━━━━━━━━━━",
        "",
    ]

    if not subset:
        lines.append("<i>No achievements in this category yet.</i>")
    else:
        for index, award in enumerate(subset):
            description = html.escape(award["description"] or "")

            # Highlight important numbers and personal records.
            description = re.sub(
                r"(\d+(?:\.\d+)?%|\d+(?:\.\d+)? percentage points|"
                r"\brank \d+\b|\d+ consecutive)",
                r"<b>\1</b>",
                description,
                flags=re.IGNORECASE,
            )

            lines.append(f"🏆 <b>{html.escape(award['title'])}</b>")
            lines.append(description)

            date = (award["earned_at"] or "")[:10]
            tournament = award["tournament_code"]

            metadata = []
            if date:
                metadata.append(f"📅 {html.escape(date)}")
            if tournament:
                metadata.append(
                    f"🏟 <code>{html.escape(tournament)}</code>"
                )

            if metadata:
                lines.append(" · ".join(metadata))

            if index < len(subset) - 1:
                lines.extend(["", "━━━━━━━━━━━━━━━━━━", ""])

    rows = [
        [
            InlineKeyboardButton(
                f"{'✓ ' if key == category else ''}{name} ({category_counts[key]})",
                callback_data=f"dash:achievements:{player_id}:{key}:0",
            )
        ]
        for key, (name, _) in ACHIEVEMENT_CATEGORIES.items()
    ]

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            "⬅️ Newer",
            callback_data=f"dash:achievements:{player_id}:{category}:{page-1}",
        ))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton(
            "Older ➡️",
            callback_data=f"dash:achievements:{player_id}:{category}:{page+1}",
        ))
    if nav:
        rows.append(nav)

    rows.extend([
        [InlineKeyboardButton(
            "👤 Player profile", callback_data=f"dash:player:{player_id}"
        )],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])

    await _edit(query, "\n".join(lines).rstrip(), InlineKeyboardMarkup(rows))


async def _show_player_analysis(query, group_id, player_id, section):
    with connect() as db:
        player = db.execute("""
            SELECT player_id, display_name
            FROM players WHERE player_id=? AND group_id=?
        """, (player_id, group_id)).fetchone()

    if not player:
        await _edit(
            query, "Player not found.",
            _back_keyboard(("👥 Players", "dash:players:0")),
        )
        return

    if section == "partners":
        stats = get_player_partnership_stats(group_id, player_id)
        rows = [[
            short_name(x["partner"], 12), str(x["mp"]),
            f'{x["w"]}-{x["l"]}', f'{x["win_pct"]:.0f}%',
            f'{x["gd"]:+d}',
        ] for x in stats]
        body = (
            _player_stats_table(["Partner", "MP", "W-L", "Win%", "GD"], rows)
            if rows else "No completed doubles partnerships yet."
        )
        text = (
            f"👤 <b>{html.escape(player['display_name'])}</b>\n"
            "🤝 <b>PARTNERSHIP RECORD</b>\n\n"
            f"{body}"
        )
        await _edit(
            query, text,
            _back_keyboard(
                ("👤 Player profile", f"dash:player:{player_id}"),
                ("👥 Player directory", "dash:players:0"),
            ),
        )
        return

    partner_stats = get_americano_partner_stats(group_id, player_id)
    opponent_stats = get_americano_opponent_stats(group_id, player_id)
    formatted = format_americano_partner_performance(
        partner_stats, opponent_stats
    )
    opponent_heading = "<b>⚔️ OPPONENT ANALYSIS · INDIVIDUAL</b>"
    split_at = formatted.index(opponent_heading) if opponent_heading in formatted else len(formatted)

    if section == "partners":
        heading = "🤝 <b>PARTNERSHIP PERFORMANCE</b>"
        body = formatted[:split_at]
    else:
        heading = "⚔️ <b>OPPONENT ANALYSIS</b>"
        body = formatted[split_at:]

    text = (
        f"👤 <b>{html.escape(player['display_name'])}</b>\n"
        f"{heading}\n\n"
        + "\n".join(body)
    )
    await _edit(
        query,
        text,
        _back_keyboard(
            ("👤 Player profile", f"dash:player:{player_id}"),
            ("👥 Player directory", "dash:players:0"),
        ),
    )


async def _show_player_match_history(query, group_id, player_id, page=0):
    with connect() as db:
        player = db.execute("""
            SELECT player_id, display_name
            FROM players WHERE player_id=? AND group_id=?
        """, (player_id, group_id)).fetchone()

    if not player:
        await _edit(
            query, "Player not found.",
            _back_keyboard(("👥 Players", "dash:players:0")),
        )
        return

    history = get_player_match_history(group_id, player_id)
    page_size = 5
    pages = max(1, math.ceil(len(history) / page_size))
    page = max(0, min(page, pages - 1))
    subset = history[::-1][page * page_size:(page + 1) * page_size]

    lines = [
        f"🕒 <b>MATCH HISTORY · {html.escape(player['display_name'])}</b>",
        f"Page {page + 1}/{pages} · {len(history)} completed matches",
        "",
    ]
    labels = {
        "singles": "Singles",
        "fixed_doubles": "Fixed Doubles",
        "americano_doubles": "Americano",
    }
    if not subset:
        lines.append("<i>No completed matches yet.</i>")

    for item in subset:
        lines.extend([
            f"{'🟢 WIN' if item['result'] == 'W' else '🔴 LOSS'} · "
            f"<b>{item['scored']}–{item['conceded']}</b>",
            f"{html.escape(item['tournament_code'])} · "
            f"Match {item['match_number']} · "
            f"{labels.get(item['format'], item['format'])}",
        ])
        if item["partner"]:
            lines.append("Partner: " + html.escape(item["partner"]))
        lines.append("Opponents: " + html.escape(" & ".join(item["opponents"])))
        lines.append("Date: " + html.escape(item["played_at"]))
        lines.append("")

    rows = []
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            "⬅️ Newer",
            callback_data=f"dash:matchhistory:{player_id}:{page-1}",
        ))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton(
            "Older ➡️",
            callback_data=f"dash:matchhistory:{player_id}:{page+1}",
        ))
    if nav:
        rows.append(nav)
    rows.extend([
        [InlineKeyboardButton("👤 Player profile", callback_data=f"dash:player:{player_id}")],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(query, "\n".join(lines).rstrip(), InlineKeyboardMarkup(rows))


async def _show_my_profile(query, group_id, user_id):
    with connect() as db:
        player = db.execute("""
            SELECT player_id FROM players
            WHERE group_id=? AND telegram_user_id=?
        """, (group_id, user_id)).fetchone()
    if not player:
        await _edit(
            query,
            "🙋 <b>MY PROFILE</b>\n\nYour Telegram account is not linked to a player profile.\nUse /join inside the pickleball group.",
            _back_keyboard(),
        )
        return
    await _show_player(query, group_id, player["player_id"])


async def _show_reports(query, group_id):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Career Leaderboard", callback_data="dash:career")],
        [InlineKeyboardButton("🏅 Career Records", callback_data="dash:career_records")],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(
        query,
        "📈 <b>REPORTS & ANALYTICS</b>\n\n"
        "Explore group-wide career rankings and records. "
        "Tournament results are available under Tournaments.",
        keyboard,
    )


async def _show_career(query, group_id):
    stats = get_career_stats(group_id)
    records = get_tournament_records(group_id)
    qualified, emerging = rank_career_entries(stats, records)

    def career_table(items, show_score):
        name_width = max(
            8,
            max((len(str(item["player"])) for item in items), default=0),
        )
        header = (
            f'{"Player":<{name_width}} {"Score":>5} '
            f'{"G-S-B":>5} {"W%":>5} {"GD/M":>6}'
        )
        rows = [html.escape(header), "─" * len(header)]

        for item in items[:20]:
            name = str(item["player"])
            score = (
                f'{item["career_score"]:.1f}'
                if show_score and item.get("career_score") is not None
                else "—"
            )
            medals = (
                f'{item["championships"]}-'
                f'{item["runner_up"]}-'
                f'{item["third_place"]}'
            )
            row = (
                f'{name:<{name_width}} {score:>5} '
                f'{medals:>5} {item["win_pct"]:>5.1f} '
                f'{item["gd_per_match"]:>+6.2f}'
            )
            rows.append(html.escape(row))

        return "<pre>" + "\n".join(rows) + "</pre>"

    lines = [
        "📊 <b>CAREER LEADERBOARD</b>",
        "Score / 100",
        "",
    ]

    if qualified:
        lines.append(career_table(qualified, True))
    else:
        lines.append("No qualified players yet.")

    lines.extend([
        "",
        f"🌱 <b>EMERGING PLAYERS · {len(emerging)}</b>",
    ])

    if emerging:
        lines.append(career_table(emerging, False))
    else:
        lines.append("No emerging players.")

    lines.extend([
        "",
        "📊 <b>SCORE WEIGHTS (100%)</b>",
        "🏅 Tournament wins   35%",
        "   Runner-up         10%",
        "   Third place        5%",
        "📈 Point diff./match 30%",
        "🎯 Match win rate    20%",
        "",
        "🔓 Qualification: 3 tournaments + 10 matches",
    ])

    await _edit(
        query,
        "\n".join(lines),
        _back_keyboard(
            ("🏅 Career Records", "dash:career_records"),
            ("📈 Reports", "dash:reports"),
        ),
    )


async def _show_career_records(query, group_id, section=None):
    if section is None:
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "🏆 Match Performance",
                    callback_data="dash:career_records:performance",
                ),
                InlineKeyboardButton(
                    "🔥 Recent Form",
                    callback_data="dash:career_records:recent",
                ),
            ],
            [
                InlineKeyboardButton(
                    "🎯 Scoring Statistics",
                    callback_data="dash:career_records:scoring",
                ),
                InlineKeyboardButton(
                    "🥇 Tournament Medals",
                    callback_data="dash:career_records:medals",
                ),
            ],
            [InlineKeyboardButton(
                "📊 Career Leaderboard", callback_data="dash:career"
            )],
            [InlineKeyboardButton(
                "📈 Reports", callback_data="dash:reports"
            )],
        ])
        await _edit(
            query,
            "🏅 <b>INDIVIDUAL CAREER RECORDS</b>\n\n"
            "Choose the statistics you want to view.",
            keyboard,
        )
        return

    stats = get_career_stats(group_id)
    records = get_tournament_records(group_id)
    record_lines = career_records_tables(stats, records, group_id)

    headings = {
        "medals": "🏅 <b>TOURNAMENT MEDALS</b>",
        "performance": "🏆 <b>MATCH PERFORMANCE</b>",
        "scoring": "🎯 <b>SCORING STATISTICS</b>",
        "recent": "🔥 <b>RECENT FORM · LAST 10</b>",
    }

    if section not in headings:
        await _show_career_records(query, group_id)
        return

    starts = [
        index for index, line in enumerate(record_lines)
        if line.startswith(tuple(headings.values()))
    ]
    sections = {}
    for index, start in enumerate(starts):
        heading = record_lines[start]
        key = next(key for key, value in headings.items() if value == heading)
        end = starts[index + 1] if index + 1 < len(starts) else len(record_lines)
        sections[key] = record_lines[start:end]

    if section not in sections:
        raise RuntimeError(f"Career record section missing: {section}")

    message = "\n".join([
        "🏅 <b>INDIVIDUAL CAREER RECORDS</b>",
        "",
        *sections[section],
    ])

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "⬅️ Career Records", callback_data="dash:career_records"
        )],
        [
            InlineKeyboardButton(
                "📊 Career Leaderboard", callback_data="dash:career"
            ),
            InlineKeyboardButton(
                "📈 Reports", callback_data="dash:reports"
            ),
        ],
    ])
    await _edit(query, message, keyboard)

async def _show_admin(query, group_id, user_id):
    if not is_admin(user_id):
        await _edit(query, "Administrator access required.", _back_keyboard())
        return
    with connect() as db:
        counts = db.execute("""
            SELECT
              (SELECT COUNT(*) FROM players WHERE group_id=? AND is_active=1) AS players,
              (SELECT COUNT(*) FROM tournaments WHERE group_id=?) AS tournaments,
              (SELECT COUNT(*) FROM matches m JOIN tournaments t ON t.tournament_id=m.tournament_id WHERE t.group_id=?) AS matches
        """, (group_id, group_id, group_id)).fetchone()
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Create tournament", callback_data="dash:new")],
        [InlineKeyboardButton("➕ Add player", callback_data="dash:addplayer")],
        [InlineKeyboardButton("📣 Announce matches", callback_data="dash:announce")],
        [InlineKeyboardButton("🧪 Manage simulations", callback_data="dash:simlist")],
        [InlineKeyboardButton("🗑 Delete tournament", callback_data="dash:deletelist")],
        [InlineKeyboardButton("🗄️ Database overview", callback_data="dash:db")],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(
        query,
        "⚙️ <b>ADMIN PANEL</b>\n\n"
        f"Active players: <b>{counts['players']}</b>\n"
        f"Tournaments: <b>{counts['tournaments']}</b>\n"
        f"Fixtures: <b>{counts['matches']}</b>\n\n"
        "Administrative actions are restricted to configured bot administrators.",
        keyboard,
    )


async def _show_simulation_admin(query, group_id):
    if not is_admin(query.from_user.id):
        await _edit(query, "Administrator access required.", _back_keyboard())
        return

    eligible = [
        x for x in _tournaments(group_id)
        if x["status"] in ("completed", "abandoned", "cancelled")
    ]
    lines = [
        "🧪 <b>SIMULATION MANAGEMENT</b>", "",
        "Mark test tournaments as simulations to exclude them from official records.", ""
    ]
    rows = []

    if not eligible:
        lines.append("No completed, abandoned or cancelled tournaments found.")
    else:
        for item in eligible:
            code = item["tournament_code"]
            name = item["tournament_name"] or code
            marked = bool(item.get("is_simulation"))
            label = "🧪 Simulation" if marked else _format_status(item["status"])
            lines.append(
                f"{label} · <b>{html.escape(name)}</b> · <code>{html.escape(code)}</code>"
            )
            rows.append([InlineKeyboardButton(
                ("Unmark" if marked else "Mark as simulation") + f" · {code}",
                callback_data=f"dash:simtoggle:{code}:{0 if marked else 1}",
            )])

    rows.extend([
        [InlineKeyboardButton("⚙️ Admin panel", callback_data="dash:admin")],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])
    await _edit(query, "\n".join(lines), InlineKeyboardMarkup(rows))


def _latest_active_tournament(group_id):
    """Return the newest active tournament for this group."""
    active = get_active_tournaments(group_id)
    return active[-1] if active else None


async def nextmatch_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = _group_id(update)
    if group_id is None:
        await update.effective_message.reply_text("Use this command in your pickleball group.")
        return

    tournament = _latest_active_tournament(group_id)
    if not tournament:
        await update.effective_message.reply_text("There is no open tournament.")
        return

    code = tournament["tournament_code"]
    _, fixtures = get_fixtures(group_id, code)
    match = next((m for m in fixtures if m["status"] == "scheduled"), None)

    if not match:
        await update.effective_message.reply_text(
            f"🏁 Tournament {code} has no pending matches."
        )
        return

    user = update.effective_user
    if not user:
        await update.effective_message.reply_text("Unable to identify the user.")
        return

    await _send_score_entry_prompt(
        update.effective_message,
        context,
        user.id,
        group_id,
        code,
        match,
    )


async def fixtures_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = _group_id(update)
    if group_id is None:
        await update.effective_message.reply_text("Use this command in your pickleball group.")
        return

    tournament = _latest_active_tournament(group_id)
    if not tournament:
        await update.effective_message.reply_text("There is no open tournament.")
        return

    code = tournament["tournament_code"]
    _, fixtures = get_fixtures(group_id, code)
    if not fixtures:
        await update.effective_message.reply_text(f"No fixtures found for {code}.")
        return

    header = (
        f"📅 FIXTURES · {code}\n"
        f"Total matches: {len(fixtures)}\n\n"
    )
    chunks = []
    current = header

    for match in fixtures:
        block = format_court_match(match) + "\n\n"

        if len(current) + len(block) > 3800 and current != header:
            chunks.append(current.rstrip())
            current = f"📅 FIXTURES · {code} (continued)\n\n"

        current += block

    if current.strip():
        chunks.append(current.rstrip())

    for chunk in chunks:
        await update.effective_message.reply_text(chunk, parse_mode="HTML")


async def enterscore_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = _group_id(update)
    if group_id is None:
        await update.effective_message.reply_text("Use this command in your pickleball group.")
        return

    tournament = _latest_active_tournament(group_id)
    if not tournament:
        await update.effective_message.reply_text("There is no open tournament.")
        return

    code = tournament["tournament_code"]
    _, fixtures = get_fixtures(group_id, code)
    pending = [m for m in fixtures if m["status"] == "scheduled"]

    if not pending:
        await update.effective_message.reply_text(
            f"🎯 Tournament {code} has no pending matches."
        )
        return

    keyboard = InlineKeyboardMarkup([
        [_score_match_button(code, match)] for match in pending
    ])

    await update.effective_message.reply_text(
        f"🎯 <b>ENTER SCORE · {html.escape(code)}</b>\n"
        "Choose a pending match:",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


async def dashboard_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = _group_id(update)
    if group_id is None:
        await update.effective_message.reply_text(
            "🏓 Add the bot to your pickleball group and use /start there to open its dashboard."
        )
        return
    user = update.effective_user
    await update.effective_message.reply_text(
        "🏓 <b>PICKLEBALL TOURNAMENT MANAGER</b>\n\n"
        "Choose an option below. To get started:\n"
        "<b>1.</b> Join as a player\n"
        "<b>2.</b> Open a tournament\n"
        "<b>3.</b> Enter a match score",
        reply_markup=build_dashboard_keyboard(is_admin(user.id if user else None)),
        parse_mode="HTML",
    )


async def _show_pending_matches(query, group_id, code, page=0):
    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament:
        await _edit(query, "Tournament not found.", _back_keyboard())
        return

    pending = [m for m in fixtures if m["status"] == "scheduled"]
    pages = max(1, math.ceil(len(pending) / PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    subset = pending[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]

    lines = [
        f"⏳ <b>PENDING MATCHES · {html.escape(code)}</b>",
        f"Pending fixtures: <b>{len(pending)}</b>",
        f"Page {page + 1}/{pages}",
    ]

    if subset:
        for index, match in enumerate(subset):
            lines.append(format_court_match(match))
    else:
        lines.append("🎉 No pending matches in this tournament.")

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            "⬅️ Previous",
            callback_data=f"dash:pending:{code}:{page - 1}",
        ))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton(
            "Next ➡️",
            callback_data=f"dash:pending:{code}:{page + 1}",
        ))

    rows = [nav] if nav else []
    rows.extend([
        [InlineKeyboardButton(
            "🏆 Tournament",
            callback_data=f"dash:tournament:{code}",
        )],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])

    await _edit(query, "\n\n".join(lines), InlineKeyboardMarkup(rows))


async def _show_player_workload(query, group_id, code):
    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament:
        await _edit(query, "Tournament not found.", _back_keyboard())
        return

    workload = {}

    for match in fixtures:
        if match.get("format") == "singles":
            participants = (match.get("team_a1"), match.get("team_b1"))
        else:
            participants = (
                match.get("team_a1"), match.get("team_a2"),
                match.get("team_b1"), match.get("team_b2"),
            )

        participants = {
            str(name).strip()
            for name in participants
            if name is not None and str(name).strip()
        }

        for name in participants:
            counts = workload.setdefault(
                name, {"played": 0, "pending": 0, "resolved": 0}
            )

            if match["status"] == "completed":
                counts["played"] += 1
            elif match["status"] == "scheduled":
                counts["pending"] += 1
            elif match["status"] in ("forfeited", "abandoned"):
                counts["resolved"] += 1

    lines = [
        f"👥 <b>PLAYER WORKLOAD · {html.escape(code)}</b>",
        "",
        "<i>Players with the most remaining matches appear first.</i>",
        "",
    ]

    if not workload:
        lines.append("No player fixtures found.")
    else:
        ordered = sorted(
            workload.items(),
            key=lambda item: (
                -item[1]["pending"],
                item[1]["played"],
                item[0].casefold(),
            ),
        )

        table_rows = [
            f"{'PLAYER':<16} {'PLAYED':>6} {'REMAINING':>10}"
        ]

        for name, counts in ordered:
            safe_name = html.escape(name)
            table_rows.append(
                f"{safe_name:<16} "
                f"{counts['played']:>6} "
                f"{counts['pending']:>10}"
            )

        lines.append(
            "<pre>" + "\n".join(table_rows) + "</pre>"
        )

        total_pending = sum(v["pending"] for v in workload.values())
        lines.extend([
            "",
            "━━━━━━━━━━━━━━━━━━━━",
            f"⏳ <b>Total remaining appearances: {total_pending}</b>",
            "<i>Each scheduled fixture counts once for every participating player.</i>",
        ])

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🏆 Tournament",
            callback_data=f"dash:tournament:{code}",
        )],
        [InlineKeyboardButton("🏠 Dashboard", callback_data="dash:home")],
    ])

    await _edit(query, "\n".join(lines), keyboard)



def _live_score_keyboard(match_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("− A", callback_data=f"live:dec:{match_id}:A"),
            InlineKeyboardButton("+ A", callback_data=f"live:inc:{match_id}:A"),
            InlineKeyboardButton("− B", callback_data=f"live:dec:{match_id}:B"),
            InlineKeyboardButton("+ B", callback_data=f"live:inc:{match_id}:B"),
        ],
        [
            InlineKeyboardButton("↩️ Undo", callback_data=f"live:undo:{match_id}"),
            InlineKeyboardButton("✅ Confirm Result", callback_data=f"live:confirm:{match_id}"),
        ],
    ])


def _live_score_confirmation_keyboard(match_id, revision):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🏁 Submit Official Result",
            callback_data=f"live:finalize:{match_id}:{revision}",
        )],
        [InlineKeyboardButton(
            "↩️ Back to Live Score",
            callback_data=f"live:resume:{match_id}",
        )],
    ])


def _live_score_display(group_id, state, notice=None, confirming=False):
    tournament, fixtures = get_fixtures(group_id, state["tournament_code"])
    if not tournament:
        raise ValueError("Tournament not found.")

    match = next(
        (item for item in fixtures
         if item["match_id"] == state["match_id"]),
        None,
    )
    if not match:
        raise ValueError("Match not found.")

    a1 = html.escape(str(match["team_a1"]))
    b1 = html.escape(str(match["team_b1"]))

    if match["format"] == "singles":
        team_a = a1
        team_b = b1
    else:
        team_a = f"{a1} + {html.escape(str(match['team_a2']))}"
        team_b = f"{b1} + {html.escape(str(match['team_b2']))}"

    if match["format"] == "americano_doubles":
        target = tournament.get("points_target") or 15
        format_label = f"Americano · first to {target}"
    elif match["format"] == "singles":
        target = 15
        format_label = "Singles · 15, win by 2"
    else:
        target = 15
        format_label = "Fixed Doubles · 15, win by 2"

    with connect() as db:
        actor = db.execute("""
            SELECT display_name
            FROM players
            WHERE group_id = ? AND telegram_user_id = ?
            LIMIT 1
        """, (group_id, state["updated_by"])).fetchone()

    actor_name = actor["display_name"] if actor else f"Admin ({state['updated_by']})"
    status = state["status"].upper()

    lines = [
        "🏓 <b>LIVE MATCH SCORE</b>",
        f"<code>{html.escape(state['tournament_code'])}</code> · "
        f"Match {state['match_number']} · Court {state['court_number']}",
        f"<i>{html.escape(format_label)}</i>",
        "",
        f"🅰️ <b>{team_a}</b>",
        f"🅱️ <b>{team_b}</b>",
        "",
        f"<b>{state['score_a']}  —  {state['score_b']}</b>",
        "",
        f"Revision: <code>{state['revision']}</code>",
        f"Last update: {html.escape(str(state['updated_at']))}",
        f"By: <b>{html.escape(str(actor_name))}</b>",
        f"Status: <b>{status}</b>",
    ]

    if notice:
        lines.extend(["", f"⚠️ {html.escape(str(notice))}"])

    if confirming:
        lines.extend([
            "",
            "⚠️ <b>CONFIRM OFFICIAL RESULT</b>",
            "Submitting will record this result in the tournament.",
            "Standings, statistics and achievements will then be updated.",
        ])

    keyboard = None
    if state["status"] == "active":
        keyboard = (
            _live_score_confirmation_keyboard(
                state["match_id"], state["revision"]
            )
            if confirming
            else _live_score_keyboard(state["match_id"])
        )

    return "\n".join(lines), keyboard


async def _edit_live_score(bot, state, group_id, notice=None, confirming=False):
    if state["message_chat_id"] is None or state["message_id"] is None:
        raise ValueError("Live-score Telegram message reference is missing.")

    text, keyboard = _live_score_display(
        group_id, state, notice=notice, confirming=confirming
    )
    try:
        await bot.edit_message_text(
            chat_id=state["message_chat_id"],
            message_id=state["message_id"],
            text=text,
            reply_markup=keyboard,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except BadRequest as exc:
        if "Message is not modified" not in str(exc):
            raise


async def live_score_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    parts = query.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    user_id = query.from_user.id
    group_id = _group_id(update)
    answered = False

    try:
        if group_id is None:
            await query.answer("Unable to identify this group.", show_alert=True)
            return

        if action == "start" and len(parts) == 3:
            if not can_submit_score(group_id, user_id):
                await query.answer(
                    "Only active registered players and admins can start live scoring.",
                    show_alert=True,
                )
                return

            await query.answer()
            answered = True
            match_id = int(parts[2])
            state = start_live_score(group_id, match_id, user_id)

            if state["message_chat_id"] is None:
                state = set_live_score_message(
                    group_id,
                    match_id,
                    query.message.chat_id,
                    query.message.message_id,
                )

            if not state.get("message_claimed", True):
                if state["message_chat_id"] is None:
                    raise ValueError("Unable to claim the live-score message.")
                await query.edit_message_text(
                    "A live scoreboard is already active for this match.",
                    parse_mode="HTML",
                )
                return

            await _edit_live_score(context.bot, state, group_id)
            return

        if len(parts) < 3:
            await query.answer("Invalid live-score action.", show_alert=True)
            return

        match_id = int(parts[2])
        state = get_live_score(match_id, group_id)
        if not state:
            await query.answer("Live score not found.", show_alert=True)
            return

        if (
            state["message_chat_id"] != query.message.chat_id
            or state["message_id"] != query.message.message_id
        ):
            await query.answer("This is not the active scoreboard message.", show_alert=True)
            return

        if action in ("inc", "dec", "undo", "confirm", "finalize", "resume"):
            if not can_submit_score(group_id, user_id):
                await query.answer(
                    "Only active registered players and admins can change or confirm scores.",
                    show_alert=True,
                )
                return

        await query.answer()
        answered = True

        if action in ("inc", "dec") and len(parts) == 4:
            side = parts[3].upper()
            operation = "increment" if action == "inc" else "decrement"
            state = update_live_score(
                group_id, match_id, side, operation, user_id
            )
            await _edit_live_score(context.bot, state, group_id)

        elif action == "undo":
            state = undo_live_score(group_id, match_id, user_id)
            await _edit_live_score(context.bot, state, group_id)

        elif action == "confirm":
            if state["status"] != "active":
                raise ValueError("This live score is no longer active.")
            await _edit_live_score(
                context.bot, state, group_id, confirming=True
            )

        elif action == "resume":
            await _edit_live_score(context.bot, state, group_id)

        elif action == "finalize" and len(parts) == 4:
            expected_revision = int(parts[3])
            result = finalize_live_score(
                group_id,
                match_id,
                user_id,
                expected_revision=expected_revision,
            )
            state = get_live_score(match_id, group_id)
            try:
                await _edit_live_score(context.bot, state, group_id)
            except Exception:
                logger.exception(
                    "Live scoreboard edit failed after result was saved."
                )

            # The official result is already committed. Always attempt the
            # normal result publication even if editing the live message fails.
            await publish_result(
                query.message, result, group_id, context.bot
            )

        else:
            raise ValueError("This live-score action is unavailable.")

    except PermissionError as exc:
        if not answered:
            await query.answer(str(exc), show_alert=True)
        else:
            logger.warning("Live-score permission rejected: %s", exc)
    except (ValueError, KeyError, IndexError) as exc:
        if not answered:
            await query.answer(str(exc), show_alert=True)
        else:
            try:
                state = get_live_score(int(parts[2]), group_id)
                if state and state["message_chat_id"] == query.message.chat_id \
                        and state["message_id"] == query.message.message_id:
                    await _edit_live_score(
                        context.bot, state, group_id, notice=str(exc)
                    )
                else:
                    logger.warning("Live-score callback rejected: %s", exc)
            except Exception:
                logger.exception("Could not refresh live-score message.")
    except Exception:
        logger.exception("Live-score callback failed: %s", query.data)
        if not answered:
            await query.answer(
                "Unable to process this live-score action.", show_alert=True
            )



async def dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    group_id = _group_id(update)
    if group_id is None:
        await query.edit_message_text("Unable to identify this tournament group.")
        return

    parts = query.data.split(":")
    action = parts[1] if len(parts) > 1 else "home"
    user_id = query.from_user.id

    try:
        if action == "join":
            user = query.from_user
            name = user.full_name or user.username or f"Player {user.id}"
            player, created = add_player(
                group_id,
                name,
                user.id,
                user.username,
            )
            if created:
                text = (
                    f"✅ <b>You're registered!</b>\n\n"
                    f"Player: <b>{html.escape(player['display_name'])}</b>\n"
                    "You can now enter scores and appear on leaderboards."
                )
            else:
                text = (
                    f"✅ <b>You're already registered</b>\n\n"
                    f"Player: <b>{html.escape(player['display_name'])}</b>"
                )
            await _edit(
                query,
                text,
                _back_keyboard(("🏆 Tournaments", "dash:tournaments")),
            )
        elif action == "home":
            await _show_home(query, group_id, user_id)
        elif action == "tournaments" and len(parts) == 2:
            await _show_tournament_menu(query)
        elif action == "tournaments" and len(parts) == 3 and parts[2] == "current":
            await _show_tournaments(query, group_id, "current", 0)
        elif action == "tournaments" and len(parts) == 4 and parts[2] == "past":
            await _show_tournaments(query, group_id, "past", int(parts[3]))
        elif action == "tournament" and len(parts) == 3:
            await _show_tournament(query, group_id, parts[2])
        elif action == "fixtures" and len(parts) == 2:
            active = _tournaments(group_id, active_only=True)
            if active:
                await _edit(query, "📅 <b>Choose an active tournament</b>", _tournament_keyboard(active))
            else:
                await _edit(query, "No active tournaments have fixtures.", _back_keyboard())
        elif action == "fixtures" and len(parts) == 4:
            await _show_fixtures(query, group_id, parts[2], int(parts[3]))
        elif action == "pending" and len(parts) == 4:
            await _show_pending_matches(
                query, group_id, parts[2], int(parts[3])
            )
        elif action == "workload" and len(parts) == 3:
            await _show_player_workload(query, group_id, parts[2])
        elif action == "leaderboards":
            await _show_leaderboards_menu(query, group_id)
        elif action == "tournamentstandings":
            await _edit(
                query,
                "🏆 <b>Choose a tournament leaderboard</b>",
                _tournament_keyboard(_tournaments(group_id)),
            )
        elif action == "awards":
            await _show_awards(query, group_id)
        elif action == "leaderboard" and len(parts) == 3:
            await _show_leaderboard(query, group_id, parts[2])
        elif action == "recentlist" and len(parts) == 3:
            await _show_recent_standings_list(
                query, group_id, int(parts[2])
            )
        elif action == "recentstandings" and len(parts) == 3:
            await _show_recent_standings(
                query, group_id, int(parts[2])
            )
        elif action == "players":
            await _show_players(query, group_id, int(parts[2]) if len(parts) > 2 else 0)
        elif action == "player" and len(parts) == 3:
            await _show_player(query, group_id, int(parts[2]))
        elif action == "achievements" and len(parts) == 5:
            await _show_player_achievements(
                query, group_id, int(parts[2]), parts[3], int(parts[4])
            )
        elif action == "partnerstats" and len(parts) == 3:
            await _show_player_analysis(
                query, group_id, int(parts[2]), "partners"
            )
        elif action == "opponentstats" and len(parts) == 3:
            await _show_player_analysis(
                query, group_id, int(parts[2]), "opponents"
            )
        elif action == "matchhistory" and len(parts) == 4:
            await _show_player_match_history(
                query, group_id, int(parts[2]), int(parts[3])
            )
        elif action == "tournamentmenu":
            await _show_tournament_menu(query)
        elif action == "playermenu":
            await _show_player_menu(query)
        elif action == "analytics":
            await _show_analytics_menu(query)
        elif action == "myprofile":
            await _show_my_profile(query, group_id, user_id)
        elif action == "reports":
            await _show_reports(query, group_id)
        elif action == "career":
            await _show_career(query, group_id)
        elif action == "career_records":
            section = parts[2] if len(parts) == 3 else None
            await _show_career_records(query, group_id, section)
        elif action == "score" and len(parts) == 3:
            await _show_score_matches(query, group_id, parts[2], context)
        elif action in ("scoremove", "scoreprev") and len(parts) == 3:
            tournament, fixtures = get_fixtures(group_id, parts[2])
            if not tournament or tournament["status"] != "active":
                await _edit(query, "This tournament is not active.", _back_keyboard())
            else:
                pending = [m for m in fixtures if m["status"] == "scheduled"]
                navigation = context.user_data.setdefault(
                    DASHBOARD_SCORE_NAV_KEY, {}
                )
                nav_key = _score_navigation_key(group_id, parts[2])
                current_id = navigation.get(nav_key)

                if action == "scoreprev":
                    selected = _previous_pending_score_match(
                        pending, fixtures, current_id
                    )
                else:
                    selected = _next_pending_score_match(
                        pending, fixtures, current_id
                    )

                if selected:
                    navigation[nav_key] = selected["match_id"]

                await _show_score_matches(
                    query, group_id, parts[2], context
                )
        elif action == "scorechoose" and len(parts) == 3:
            await _show_score_match_choices(query, group_id, parts[2])
        elif action == "scorematch" and len(parts) == 4:
            await _show_score_mode_choice(
                query, group_id, parts[2], parts[3]
            )
        elif action == "scoremanual" and len(parts) == 4:
            await _begin_score_entry(
                query, context, group_id, parts[2], parts[3]
            )
        elif action == "scoreteam" and len(parts) == 4:
            await _begin_score_entry(
                query, context, group_id, parts[2], parts[3], mode="team"
            )
        elif action == "forfeitlist" and len(parts) == 3:
            await _show_forfeit_matches(query, group_id, parts[2])
        elif action == "forfeitside" and len(parts) == 4:
            await _show_forfeit_sides(query, group_id, parts[2], parts[3])
        elif action == "forfeitconfirm" and len(parts) == 5:
            await _confirm_dashboard_forfeit(
                query, group_id, parts[2], parts[3], parts[4]
            )
        elif action == "forfeitapply" and len(parts) == 5:
            await _apply_dashboard_forfeit(
                query, group_id, parts[2], parts[3], parts[4]
            )
        elif action == "abandonremaining" and len(parts) == 3:
            await _show_bulk_abandon_confirmation(
                query, context, group_id, parts[2]
            )
        elif action == "abandonconfirm" and len(parts) == 3:
            await _apply_bulk_abandonment(
                query, context, group_id, parts[2]
            )
        elif action == "scoreconfirm":
            await _confirm_dashboard_score(query, context, group_id)
        elif action == "scoreedit":
            draft = context.user_data.get(DASHBOARD_SCORE_KEY)
            if _owns_dashboard_score_draft(query, draft):
                await _begin_score_entry(
                    query, context, group_id, draft["code"], draft["match_id"],
                    mode=draft.get("mode", "manual"),
                )
        elif action == "scorecancel":
            draft = context.user_data.get(DASHBOARD_SCORE_KEY)
            if _owns_dashboard_score_draft(query, draft):
                context.user_data.pop(DASHBOARD_SCORE_KEY, None)
                await _edit(
                    query,
                    "Score entry cancelled. No result was recorded.",
                    _back_keyboard(),
                )
        elif action == "simlist":
            await _show_simulation_admin(query, group_id)
        elif action == "simtoggle" and len(parts) == 4:
            if not is_admin(user_id):
                await _edit(query, "Administrator access required.", _back_keyboard())
            else:
                try:
                    set_tournament_simulation(
                        group_id, parts[2], parts[3] == "1"
                    )
                except ValueError as exc:
                    await _edit(
                        query, html.escape(str(exc)),
                        _back_keyboard(("⚙️ Admin panel", "dash:admin")),
                    )
                else:
                    await _show_simulation_admin(query, group_id)
        elif action == "deletelist":
            if not is_admin(user_id):
                await _edit(query, "Administrator access required.", _back_keyboard())
            else:
                tournaments = [
                    item for item in _tournaments(group_id)
                    if (item["status"] not in ("completed", "abandoned")
                        or item.get("is_simulation"))
                ]
                if not tournaments:
                    await _edit(query, "No eligible tournaments are available to delete.",
                                _back_keyboard(("⚙️ Admin panel", "dash:admin")))
                else:
                    rows = []
                    for item in tournaments:
                        code = item["tournament_code"]
                        label = item["tournament_name"] or code
                        rows.append([InlineKeyboardButton(
                            f"🗑 {label[:35]} · {code}",
                            callback_data=f"dash:delete:{code}",
                        )])
                    rows.append([InlineKeyboardButton(
                        "⚙️ Admin panel", callback_data="dash:admin"
                    )])
                    await _edit(query, "🗑 <b>SELECT TOURNAMENT TO DELETE</b>\n\n"
                                       "This action permanently erases the selected tournament "
                                       "and its associated records.",
                                InlineKeyboardMarkup(rows))
        elif action == "delete" and len(parts) == 3:
            if not is_admin(user_id):
                await _edit(query, "Administrator access required.", _back_keyboard())
            else:
                code = parts[2].upper()
                tournament, fixtures = get_fixtures(group_id, code)
                if not tournament:
                    await _edit(query, "Tournament not found.",
                                _back_keyboard(("🏆 Tournaments", "dash:tournaments")))
                elif (tournament["status"] in ("completed", "abandoned")
                      and not tournament.get("is_simulation")):
                    await _edit(
                        query,
                        "🏁 Completed and abandoned tournaments are protected. "
                        "Mark the tournament as a simulation first if it should be deleted.",
                        _back_keyboard(("🏆 Tournament", f"dash:tournament:{code}")),
                    )
                else:
                    completed = sum(m["status"] == "completed" for m in fixtures)
                    keyboard = InlineKeyboardMarkup([
                        [InlineKeyboardButton(
                            "⚠️ YES — PERMANENTLY DELETE",
                            callback_data=f"dash:deleteconfirm:{code}",
                        )],
                        [InlineKeyboardButton(
                            "Keep tournament",
                            callback_data="dash:deletekeep",
                        )],
                    ])
                    await _edit(
                        query,
                        "⚠️ <b>PERMANENTLY DELETE TOURNAMENT?</b>\n\n"
                        f"Name: <b>{html.escape(tournament['tournament_name'])}</b>\n"
                        f"Code: <code>{html.escape(code)}</code>\n"
                        f"Matches: <b>{len(fixtures)}</b>\n"
                        f"Completed results: <b>{completed}</b>\n\n"
                        "All fixtures, scores, audit entries, announcements and tournament "
                        "registrations will be permanently erased.\n"
                        "Shared player profiles and other tournaments will remain.\n\n"
                        "<b>This cannot be undone.</b>",
                        keyboard,
                    )
        elif action == "simulation" and len(parts) == 4:
            if not is_admin(user_id):
                await _edit(query, "Administrator access required.", _back_keyboard())
            else:
                try:
                    set_tournament_simulation(
                        group_id, parts[2], parts[3] == "1"
                    )
                except ValueError as exc:
                    await _edit(
                        query, html.escape(str(exc)),
                        _back_keyboard(("🏆 Tournaments", "dash:tournaments")),
                    )
                else:
                    await _show_tournament(query, group_id, parts[2])
        elif action == "deleteconfirm" and len(parts) == 3:
            if not is_admin(user_id):
                await _edit(query, "Administrator access required.", _back_keyboard())
            else:
                try:
                    result = delete_tournament(group_id, parts[2])
                except ValueError as exc:
                    await _edit(
                        query,
                        f"⚠️ {html.escape(str(exc))} No deletion was performed.",
                        _back_keyboard(("🏆 Tournaments", "dash:tournaments")),
                    )
                    return
                await _edit(
                    query,
                    "🗑 <b>TOURNAMENT PERMANENTLY DELETED</b>\n\n"
                    f"Tournament: <b>{html.escape(result['tournament_name'])}</b>\n"
                    f"Code: <code>{html.escape(result['tournament_code'])}</code>\n\n"
                    f"Fixtures deleted: {result['matches']}\n"
                    f"Score audit entries deleted: {result['score_audit']}\n"
                    f"Announcements deleted: {result['announcements']}\n"
                    f"Tournament registrations deleted: {result['registrations']}\n\n"
                    "Shared player profiles and unrelated tournaments were preserved.",
                    _back_keyboard(("⚙️ Admin panel", "dash:admin"),
                                   ("🏆 Tournaments", "dash:tournaments")),
                )
        elif action == "deletekeep":
            if not is_admin(user_id):
                await _edit(query, "Administrator access required.", _back_keyboard())
            else:
                await _edit(
                    query, "No changes made. The tournament remains unchanged.",
                    _back_keyboard(("⚙️ Admin panel", "dash:admin"),
                                   ("🏆 Tournaments", "dash:tournaments")),
                )
        elif action == "admin":
            await _show_admin(query, group_id, user_id)
        elif action in ("new", "addplayer", "announce", "db"):
            if not is_admin(user_id):
                await _edit(query, "Administrator access required.", _back_keyboard())
            elif action == "new":
                await _edit(query, "➕ Create a tournament using /newtournament. The existing guided wizard will open.", _back_keyboard(("⚙️ Admin panel", "dash:admin")))
            elif action == "addplayer":
                await _edit(query, "➕ Add a player using:\n<code>/addplayer Player Name</code>", _back_keyboard(("⚙️ Admin panel", "dash:admin")))
            elif action == "announce":
                await _edit(query, "📣 Publish outstanding match announcements using:\n<code>/announce TOURNAMENT_CODE</code>", _back_keyboard(("⚙️ Admin panel", "dash:admin")))
            else:
                with connect() as db:
                    row = db.execute("""
                        SELECT
                          (SELECT COUNT(*) FROM groups) AS groups_count,
                          (SELECT COUNT(*) FROM players) AS players_count,
                          (SELECT COUNT(*) FROM tournaments) AS tournaments_count,
                          (SELECT COUNT(*) FROM matches) AS matches_count,
                          (SELECT COUNT(*) FROM score_audit) AS audits_count
                    """).fetchone()
                text = (
                    "🗄️ <b>DATABASE OVERVIEW</b>\n\n"
                    f"Groups: {row['groups_count']}\nPlayers: {row['players_count']}\n"
                    f"Tournaments: {row['tournaments_count']}\nFixtures: {row['matches_count']}\n"
                    f"Score audit entries: {row['audits_count']}"
                )
                await _edit(query, text, _back_keyboard(("⚙️ Admin panel", "dash:admin")))
        elif action == "help":
            await _edit(
                query,
                DASHBOARD_HELP_TEXT,
                _back_keyboard(),
            )
        else:
            await _edit(query, "This dashboard action is unavailable. Return to the dashboard.", _back_keyboard())
    except (ValueError, KeyError, IndexError) as exc:
        await _edit(query, f"⚠️ {html.escape(str(exc))}", _back_keyboard())
    except Exception:
        logger.exception("Dashboard action failed: %s", query.data)
        await _edit(query, "⚠️ Unable to load this section. Try again or use the corresponding slash command.", _back_keyboard())


def get_dashboard_handlers():
    return [
        CommandHandler("dashboard", dashboard_command),
        CommandHandler("nextmatch", nextmatch_command),
        CommandHandler("fixtures", fixtures_command),
        CommandHandler("enterscore", enterscore_command),
        CallbackQueryHandler(dashboard_callback, pattern=r"^dash:"),
        CallbackQueryHandler(live_score_callback, pattern=r"^live:"),
    ]
