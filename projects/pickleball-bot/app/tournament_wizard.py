import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from chat_context import resolve_group_id
from match_display import format_court_match

from database import (
    list_players,
    create_tournament,
    get_fixtures,
)

logger = logging.getLogger("pickleball_bot.wizard")


def draft_key(chat_id):
    return f"tournament_draft_{chat_id}"


def get_draft(context, chat_id):
    return context.user_data.get(draft_key(chat_id))


def format_name(fmt):
    return {
        "singles": "Singles",
        "fixed_doubles": "Fixed Doubles",
        "americano_doubles": "Americano Doubles",
    }.get(fmt, fmt)


def scoring_name(scoring):
    return {
        "service_point": "Service Point",
        "rally_point": "Rally Point",
        "legacy": "Existing Americano scoring",
    }.get(scoring, scoring)


def americano_match_count(player_count, schedule):
    if schedule == "standard":
        if player_count >= 10:
            return player_count * 2

        minimum = (player_count * (player_count - 1) + 3) // 4
        step = 1
        while (4 * step) % player_count:
            step += 1
        return ((minimum + step - 1) // step) * step

    if schedule == "all_combinations":
        return (player_count * (player_count - 1) + 3) // 4

    raise ValueError("Invalid Americano schedule mode.")


def americano_schedule_name(schedule):
    return {
        "standard": "Standard Americano",
        "all_combinations": "All Partner Combinations",
    }.get(schedule, schedule)


def match_sides(match, fmt):
    if fmt == "singles":
        return match["team_a1"], match["team_b1"]
    return (
        f'{match["team_a1"]} & {match["team_a2"]}',
        f'{match["team_b1"]} & {match["team_b2"]}',
    )


def player_keyboard(players, selected):
    rows = []

    for player in players:
        pid = player["player_id"]
        mark = "✅" if pid in selected else "⬜"
        rows.append([
            InlineKeyboardButton(
                f"{mark} {player['display_name']}",
                callback_data=f"tw:player:{pid}",
            )
        ])

    rows.append([
        InlineKeyboardButton("☑️ Select All", callback_data="tw:all"),
        InlineKeyboardButton("Clear All", callback_data="tw:none"),
    ])
    rows.append([
        InlineKeyboardButton("⬅️ Back", callback_data="tw:back"),
        InlineKeyboardButton("Continue ➡️", callback_data="tw:players_done"),
    ])
    rows.append([
        InlineKeyboardButton("Cancel ❌", callback_data="tw:cancel")
    ])
    return InlineKeyboardMarkup(rows)


async def show_format_options(query, draft):
    options = [
        ("singles", "🎾 Singles"),
        ("fixed_doubles", "👥 Fixed Doubles"),
        ("americano_doubles", "🔄 Americano Doubles"),
    ]
    keyboard = []
    for value, label in options:
        mark = "✅ " if draft.get("format") == value else ""
        keyboard.append([
            InlineKeyboardButton(
                mark + label,
                callback_data=f"tw:format:{value}",
            )
        ])
    keyboard.append([
        InlineKeyboardButton("Cancel ❌", callback_data="tw:cancel")
    ])
    await query.edit_message_text(
        "🏓 <b>NEW TOURNAMENT</b>\n\n"
        "<b>Choose a format</b>\n"
        "Singles: 1 vs 1\n"
        "Fixed Doubles: teams stay together\n"
        "Americano: partners rotate",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="HTML",
    )


async def show_scoring_options(query, draft):
    options = [
        ("service_point", "Service Point"),
        ("rally_point", "Rally Point"),
    ]
    keyboard = [[
        InlineKeyboardButton(
            ("✅ " if draft.get("scoring_type") == value else "") + label,
            callback_data=f"tw:scoring:{value}",
        )
    ] for value, label in options]
    keyboard.append([
        InlineKeyboardButton("⬅️ Back", callback_data="tw:back"),
        InlineKeyboardButton("Cancel ❌", callback_data="tw:cancel"),
    ])
    await query.edit_message_text(
        "🎯 SELECT SCORING SYSTEM\n\n"
        "Service Point: only the serving side can score.\n"
        "Rally Point: a point is awarded on every rally.\n\n"
        "Both formats use first to 15, win by two.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def show_players(query, draft):
    fmt = draft["format"]
    minimum = 2 if fmt == "singles" else 4
    heading = format_name(fmt).upper()
    await query.edit_message_text(
        f"👥 <b>{heading}</b>\n\n"
        "<b>Tap names to add or remove players.</b>\n"
        f"Minimum: {minimum}"
        + (
            " · Maximum: 16"
            if fmt == "americano_doubles" else ""
        )
        + (
            "\nFixed Doubles: use an even number."
            if fmt == "fixed_doubles" else ""
        ),
        reply_markup=player_keyboard(draft["players"], set(draft["selected"])),
        parse_mode="HTML",
    )


async def show_court_options(query, draft):
    keyboard = [[
        InlineKeyboardButton(
            ("✅ " if draft.get("court_count") == count else "") +
            f"{count} Court{'s' if count > 1 else ''}",
            callback_data=f"tw:court:{count}",
        )
    ] for count in range(1, 5)]
    keyboard.append([
        InlineKeyboardButton("⬅️ Back", callback_data="tw:back"),
        InlineKeyboardButton("Cancel ❌", callback_data="tw:cancel"),
    ])
    await query.edit_message_text(
        "🏟️ Select the number of courts:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def show_americano_schedule_options(query, draft):
    player_count = len(draft["selected"])
    options = (
        ("standard", "Standard Americano"),
        ("all_combinations", "All Partner Combinations"),
    )

    keyboard = []
    for value, label in options:
        matches = americano_match_count(player_count, value)
        mark = "✅ " if draft.get("americano_schedule") == value else ""
        keyboard.append([
            InlineKeyboardButton(
                f"{mark}{label} — {matches} matches",
                callback_data=f"tw:aschedule:{value}",
            )
        ])

    keyboard.extend([
        [InlineKeyboardButton("⬅️ Back", callback_data="tw:back")],
        [InlineKeyboardButton("Cancel ❌", callback_data="tw:cancel")],
    ])

    await query.edit_message_text(
        "📅 SELECT AMERICANO SCHEDULE\n\n"
        f"Players selected: {player_count}\n\n"
        + (
            "Standard (4–9 players): every unique partnership appears "
            "at least once.\n"
            if player_count <= 9 else
            "Standard (10–16 players): exactly 8 matches per player, "
            "with partner and opponent variety prioritised.\n"
        )
        + "All Partner Combinations: every unique partnership appears "
        "at least once.\n\n"
        "Choose the schedule:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def show_points_options(query, draft):
    keyboard = [[
        InlineKeyboardButton(
            ("✅ " if draft.get("points_target") == points else "") +
            f"{points} Points",
            callback_data=f"tw:points:{points}",
        )
        for points in (11, 15, 21)
    ]]
    keyboard.append([
        InlineKeyboardButton("⬅️ Back", callback_data="tw:back"),
        InlineKeyboardButton("Cancel ❌", callback_data="tw:cancel"),
    ])
    await query.edit_message_text(
        "🎯 Select the Americano match target:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def show_tournament_options(query, draft):
    revenge = draft["revenge_round"]
    fairness = draft["rest_fairness"]
    keyboard = [
        [InlineKeyboardButton(
            f'{"✅" if revenge else "⬜"} Revenge round',
            callback_data="tw:toggle:revenge",
        )],
        [InlineKeyboardButton(
            f'{"✅" if fairness else "⬜"} Avoid consecutive matches where possible',
            callback_data="tw:toggle:fairness",
        )],
        [
            InlineKeyboardButton("⬅️ Back", callback_data="tw:back"),
            InlineKeyboardButton("Continue ➡️", callback_data="tw:options_done"),
        ],
        [InlineKeyboardButton("Cancel ❌", callback_data="tw:cancel")],
    ]
    await query.edit_message_text(
        "⚙️ TOURNAMENT OPTIONS\n\n"
        "Revenge round: every matchup is played a second time.\n"
        "Rest fairness: the scheduler tries to avoid players playing "
        "in consecutive match batches when possible.\n\n"
        "Tap an option to enable or disable it.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


def _format_duration(minutes):
    minutes = ((int(minutes) + 4) // 5) * 5
    hours, remainder = divmod(minutes, 60)
    if hours:
        return f"{hours}h {remainder:02d}m"
    return f"{remainder} min"


def estimate_tournament_duration(draft):
    """Preview the existing scheduler and estimate elapsed tournament time."""
    from scheduler import (
        generate_fixtures,
        generate_singles_fixtures,
        generate_fixed_doubles_fixtures,
    )

    player_ids = list(dict.fromkeys(int(p) for p in draft["selected"]))
    court_count = int(draft["court_count"])
    fmt = draft["format"]
    revenge = bool(draft["revenge_round"])
    rest_fairness = bool(draft.get("rest_fairness", True))

    if fmt == "americano_doubles":
        fixtures = generate_fixtures(
            player_ids,
            court_count,
            draft.get("americano_schedule", "all_combinations"),
        )
        rounds = max(int(item["round_number"]) for item in fixtures)
        if revenge:
            rounds *= 2
        points = int(draft["points_target"])
        match_times = {
            11: (7, 10),
            15: (10, 13),
            21: (14, 18),
        }
        low_per_match, high_per_match = match_times[points]

    elif fmt == "singles":
        fixtures = generate_singles_fixtures(
            player_ids, court_count, revenge, rest_fairness
        )
        rounds = max(int(item["round_number"]) for item in fixtures)
        low_per_match, high_per_match = 10, 13

    elif fmt == "fixed_doubles":
        fixtures = generate_fixed_doubles_fixtures(
            player_ids, court_count, revenge, rest_fairness
        )
        rounds = max(int(item["round_number"]) for item in fixtures)
        low_per_match, high_per_match = 10, 13

    else:
        raise ValueError(f"Unsupported tournament format: {fmt}")

    # Matches in the same round run simultaneously.
    # Allow up to one minute to rotate between consecutive rounds,
    # plus a small allowance for entering and confirming scores.
    rotation_minutes = max(0, rounds - 1)
    low_total = rounds * low_per_match + rotation_minutes + 3
    high_total = rounds * high_per_match + rotation_minutes + 5

    return {
        "rounds": rounds,
        "low_minutes": low_total,
        "high_minutes": high_total,
    }


async def show_confirmation(query, draft):
    names = [
        p["display_name"] for p in draft["players"]
        if p["player_id"] in draft["selected"]
    ]
    fmt = draft["format"]

    lines = [
        "🏓 <b>CONFIRM TOURNAMENT</b>",
        "",
        f"🎮 <b>Format:</b> {format_name(fmt)}",
    ]

    if fmt != "americano_doubles":
        lines.extend([
            f"🎯 <b>Scoring:</b> {scoring_name(draft['scoring_type'])}",
            "🏁 <b>Target:</b> First to 15, win by two",
            f"🔁 <b>Revenge round:</b> {'Yes' if draft['revenge_round'] else 'No'}",
            f"⚖️ <b>Rest fairness:</b> {'On' if draft['rest_fairness'] else 'Off'}",
        ])
    else:
        schedule = draft.get("americano_schedule", "all_combinations")
        total_matches = americano_match_count(len(names), schedule)
        if draft["revenge_round"]:
            total_matches *= 2

        lines.extend([
            f"🎯 <b>Scoring:</b> First to {draft['points_target']}",
            f"📋 <b>Schedule:</b> {americano_schedule_name(schedule)}",
            f"🔁 <b>Revenge round:</b> {'Yes' if draft['revenge_round'] else 'No'}",
            f"📊 <b>Total matches:</b> {total_matches}",
        ])

    lines.extend([
        f"👥 <b>Players:</b> {len(names)}",
        f"🏟️ <b>Courts:</b> {draft['court_count']}",
        "",
        "━━━━━━━━━━━━━━━━━━",
        "⏱️ <b>ESTIMATED DURATION</b>",
    ])

    try:
        estimate = estimate_tournament_duration(draft)
        lines.extend([
            (
                f"🕒 <b>Estimated time:</b> "
                f"{_format_duration(estimate['low_minutes'])} – "
                f"{_format_duration(estimate['high_minutes'])}"
            ),
            f"🔄 <b>Rounds:</b> {estimate['rounds']}",
            "⏳ Approximate time, including match play, rotations",
            "   and score entry.",
        ])
    except Exception:
        logger.exception("Unable to calculate tournament duration preview")
        lines.append("⚠️ Estimated duration unavailable")

    lines.extend([
        "━━━━━━━━━━━━━━━━━━",
        "",
        "👥 <b>SELECTED PLAYERS</b>",
        *[f"• {name}" for name in names],
        "",
        "🚀 Ready to generate and publish the fixtures?",
    ])

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Generate tournament", callback_data="tw:confirm")],
        [
            InlineKeyboardButton("⬅️ Back", callback_data="tw:back"),
            InlineKeyboardButton("❌ Cancel", callback_data="tw:cancel"),
        ],
    ])
    await query.edit_message_text(
        "\n".join(lines),
        reply_markup=keyboard,
        parse_mode="HTML",
    )


async def new_tournament(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    group_id = resolve_group_id(update)

    if group_id is None:
        await message.reply_text(
            "This command is available in your tournament group "
            "or in private chat for an authorized admin."
        )
        return

    players = list_players(group_id)
    if len(players) < 2:
        await message.reply_text(
            "At least two registered players are required.\n"
            "Use /join or /addplayer Name to register players."
        )
        return

    draft = {
        "creator_id": user.id,
        "players": players,
        "selected": [],
        "stage": "format",
        "format": None,
        "scoring_type": None,
        "court_count": None,
        "points_target": 15,
        "revenge_round": False,
        "rest_fairness": True,
        "americano_schedule": "all_combinations",
    }
    context.user_data[draft_key(group_id)] = draft
    await show_format_options_for_message(message, draft)


async def show_format_options_for_message(message, draft):
    keyboard = [
        [InlineKeyboardButton("Singles", callback_data="tw:format:singles")],
        [InlineKeyboardButton("Fixed Doubles", callback_data="tw:format:fixed_doubles")],
        [InlineKeyboardButton("Americano Doubles", callback_data="tw:format:americano_doubles")],
        [InlineKeyboardButton("Cancel ❌", callback_data="tw:cancel")],
    ]
    await message.reply_text(
        "🏓 NEW TOURNAMENT\n\nChoose the tournament format:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def publish_tournament(query, context, chat_id, draft):
    try:
        fmt = draft["format"]
        result = create_tournament(
            group_id=chat_id,
            player_ids=draft["selected"],
            court_count=draft["court_count"],
            points_target=draft["points_target"],
            created_by=draft["creator_id"],
            tournament_format=fmt,
            scoring_type=draft["scoring_type"] or "legacy",
            revenge_round=draft["revenge_round"],
            rest_fairness=draft["rest_fairness"],
            americano_schedule=draft.get(
                "americano_schedule", "all_combinations"
            ),
        )

        tournament, fixtures = get_fixtures(chat_id, result["code"])
        if not tournament:
            raise RuntimeError("Tournament was created but fixtures could not be retrieved.")

        title = format_name(fmt).upper()
        lines = [
            f"🏓 {title} TOURNAMENT",
            "",
            f"🆔 Tournament: {result['code']}",
            f"👥 Players: {result['player_count']}",
            f"🏟️ Courts: {result['court_count']}",
        ]

        if fmt == "americano_doubles":
            lines.append(f"🎯 First to {result['points_target']} points")
            lines.append(
                f"📅 {americano_schedule_name(result['americano_schedule'])}"
            )
            lines.append(
                f"🔁 Revenge round: "
                f"{'Yes' if result['revenge_round'] else 'No'}"
            )
        else:
            lines.extend([
                f"🎯 {scoring_name(result['scoring_type'])}",
                "First to 15 points, win by two",
                f"🔁 Revenge round: {'Yes' if result['revenge_round'] else 'No'}",
            ])

        lines.extend([
            f"📋 Total matches: {result['match_count']}",
            "",
            "📅 COMPLETE FIXTURE",
            "",
        ])

        for match in fixtures:
            lines.append(
                format_court_match(
                    match,
                    tournament_format=fmt,
                    html_mode=False,
                    include_round=True,
                    compact=True,
                )
            )
        lines.append(
            "✅ Fixtures are published and locked.\n"
            "Use /enterscore to choose a pending match and enter its final score.\n"
            "Use /fixtures to view the schedule or /nextmatch for the next pending match."
        )

        text = "\n".join(lines)
        await query.edit_message_text(
            f"✅ Tournament {result['code']} created.\n"
            "Publishing the complete fixture below."
        )

        for start in range(0, len(text), 3800):
            await context.bot.send_message(
                chat_id=chat_id,
                text=text[start:start + 3800],
            )


        context.user_data.pop(draft_key(chat_id), None)

        # Publish the actual tournament detail dashboard in the tournament group.
        # The same dashboard view is used by normal dashboard navigation.
        try:
            from dashboard import build_tournament_dashboard_view

            dashboard_text, dashboard_keyboard = build_tournament_dashboard_view(
                chat_id, result["code"], draft["creator_id"]
            )
            await context.bot.send_message(
                chat_id=chat_id,
                text=dashboard_text,
                parse_mode="HTML",
                reply_markup=dashboard_keyboard,
            )
        except Exception:
            logger.exception("Tournament created, but dashboard publication failed")
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    f"🏆 Tournament {result['code']} was created. "
                    "Use /dashboard to open its management screen."
                ),
            )

        await query.edit_message_text(
            f"✅ Tournament {result['code']} created and published.\n"
            "The tournament dashboard is now available in the group."
        )

    except Exception:
        logger.exception("Tournament creation failed")
        await query.message.reply_text(
            "❌ Tournament creation failed. Please check the bot logs."
        )


async def tournament_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    group_id = resolve_group_id(update)

    if group_id is None:
        await query.answer("Admin access required.", show_alert=True)
        return

    draft = get_draft(context, group_id)
    if not draft:
        await query.answer()
        await query.edit_message_text(
            "This setup has expired. Start again with /newtournament."
        )
        return

    if query.from_user.id != draft["creator_id"]:
        await query.answer("Only the setup creator can change it.", show_alert=True)
        return

    action = query.data

    if action == "tw:cancel":
        await query.answer()
        context.user_data.pop(draft_key(group_id), None)
        await query.edit_message_text("Tournament setup cancelled.")
        return

    if action == "tw:back":
        stage = draft["stage"]
        if stage == "scoring":
            draft["stage"] = "format"
            await query.answer()
            await show_format_options(query, draft)
        elif stage == "players":
            if draft["format"] == "americano_doubles":
                draft["stage"] = "format"
                await query.answer()
                await show_format_options(query, draft)
            else:
                draft["stage"] = "scoring"
                await query.answer()
                await show_scoring_options(query, draft)
        elif stage == "americano_schedule":
            draft["stage"] = "players"
            await query.answer()
            await show_players(query, draft)
        elif stage == "courts":
            if draft["format"] == "americano_doubles":
                draft["stage"] = "americano_schedule"
                await query.answer()
                await show_americano_schedule_options(query, draft)
            else:
                draft["stage"] = "players"
                await query.answer()
                await show_players(query, draft)
        elif stage == "points":
            draft["stage"] = "courts"
            await query.answer()
            await show_court_options(query, draft)
        elif stage == "options":
            if draft["format"] == "americano_doubles":
                draft["stage"] = "points"
                await query.answer()
                await show_points_options(query, draft)
            else:
                draft["stage"] = "courts"
                await query.answer()
                await show_court_options(query, draft)
        elif stage == "confirm":
            draft["stage"] = "options"
            await query.answer()
            await show_tournament_options(query, draft)
        else:
            await query.answer()
        return

    if action.startswith("tw:format:"):
        if draft["stage"] != "format":
            await query.answer()
            return
        fmt = action.split(":", 2)[2]
        if fmt not in ("singles", "fixed_doubles", "americano_doubles"):
            await query.answer("Invalid format.", show_alert=True)
            return
        draft["format"] = fmt
        draft["selected"] = []
        if fmt == "americano_doubles":
            draft["scoring_type"] = "legacy"
            draft["stage"] = "players"
            await query.answer()
            await show_players(query, draft)
        else:
            draft["scoring_type"] = None
            draft["stage"] = "scoring"
            await query.answer()
            await show_scoring_options(query, draft)
        return

    if action.startswith("tw:scoring:"):
        if draft["stage"] != "scoring":
            await query.answer()
            return
        scoring = action.split(":", 2)[2]
        if scoring not in ("service_point", "rally_point"):
            await query.answer("Invalid scoring system.", show_alert=True)
            return
        draft["scoring_type"] = scoring
        draft["stage"] = "players"
        await query.answer()
        await show_players(query, draft)
        return

    if action.startswith("tw:player:"):
        if draft["stage"] != "players":
            await query.answer()
            return
        pid = int(action.rsplit(":", 1)[1])
        valid_ids = {p["player_id"] for p in draft["players"]}
        if pid not in valid_ids:
            await query.answer("Player not found.", show_alert=True)
            return
        selected = set(draft["selected"])
        if pid in selected:
            selected.remove(pid)
        else:
            if (
                draft["format"] == "americano_doubles"
                and len(selected) >= 16
            ):
                await query.answer(
                    "Americano supports a maximum of 16 players.",
                    show_alert=True,
                )
                return
            selected.add(pid)
        draft["selected"] = sorted(selected)
        await query.answer()
        await query.edit_message_reply_markup(
            reply_markup=player_keyboard(draft["players"], selected)
        )
        return

    if action in ("tw:all", "tw:none"):
        if draft["stage"] != "players":
            await query.answer()
            return
        if (
            action == "tw:all"
            and draft["format"] == "americano_doubles"
            and len(draft["players"]) > 16
        ):
            await query.answer(
                "Americano supports a maximum of 16 players. "
                "Please select players individually.",
                show_alert=True,
            )
            return

        draft["selected"] = (
            [p["player_id"] for p in draft["players"]]
            if action == "tw:all" else []
        )
        await query.answer()
        await query.edit_message_reply_markup(
            reply_markup=player_keyboard(draft["players"], set(draft["selected"]))
        )
        return

    if action == "tw:players_done":
        if draft["stage"] != "players":
            await query.answer()
            return
        count = len(draft["selected"])
        fmt = draft["format"]
        minimum = 2 if fmt == "singles" else 4
        if count < minimum:
            await query.answer(f"Select at least {minimum} players.", show_alert=True)
            return
        if fmt == "americano_doubles" and count > 16:
            await query.answer(
                "Americano supports a maximum of 16 players.",
                show_alert=True,
            )
            return
        if fmt == "fixed_doubles" and count % 2:
            await query.answer(
                "Fixed Doubles requires an even number of players.",
                show_alert=True,
            )
            return
        if fmt == "americano_doubles":
            draft["stage"] = "americano_schedule"
            await query.answer()
            await show_americano_schedule_options(query, draft)
        else:
            draft["stage"] = "courts"
            await query.answer()
            await show_court_options(query, draft)
        return

    if action.startswith("tw:aschedule:"):
        if draft["stage"] != "americano_schedule":
            await query.answer()
            return

        schedule = action.split(":", 2)[2]
        if schedule not in ("standard", "all_combinations"):
            await query.answer("Invalid schedule.", show_alert=True)
            return

        draft["americano_schedule"] = schedule
        draft["stage"] = "courts"
        await query.answer()
        await show_court_options(query, draft)
        return

    if action.startswith("tw:court:"):
        if draft["stage"] != "courts":
            await query.answer()
            return
        count = int(action.rsplit(":", 1)[1])
        if count not in (1, 2, 3, 4):
            await query.answer("Invalid court count.", show_alert=True)
            return
        draft["court_count"] = count
        if draft["format"] == "americano_doubles":
            draft["stage"] = "points"
            await query.answer()
            await show_points_options(query, draft)
        else:
            draft["stage"] = "options"
            await query.answer()
            await show_tournament_options(query, draft)
        return

    if action.startswith("tw:points:"):
        if draft["stage"] != "points":
            await query.answer()
            return
        points = int(action.rsplit(":", 1)[1])
        if points not in (11, 15, 21):
            await query.answer("Invalid target.", show_alert=True)
            return
        draft["points_target"] = points
        draft["stage"] = "options"
        await query.answer()
        await show_tournament_options(query, draft)
        return

    if action.startswith("tw:toggle:"):
        if draft["stage"] != "options":
            await query.answer()
            return
        option = action.rsplit(":", 1)[1]
        if option == "revenge":
            draft["revenge_round"] = not draft["revenge_round"]
        elif option == "fairness":
            draft["rest_fairness"] = not draft["rest_fairness"]
        else:
            await query.answer()
            return
        await query.answer()
        await show_tournament_options(query, draft)
        return

    if action == "tw:options_done":
        if draft["stage"] != "options":
            await query.answer()
            return
        draft["stage"] = "confirm"
        await query.answer()
        await show_confirmation(query, draft)
        return

    if action == "tw:confirm":
        if draft["stage"] != "confirm":
            await query.answer()
            return
        await query.answer()
        await publish_tournament(query, context, group_id, draft)
        return

    await query.answer()


def get_tournament_handlers():
    return [
        CommandHandler("newtournament", new_tournament),
        CallbackQueryHandler(tournament_callback, pattern=r"^tw:"),
    ]
