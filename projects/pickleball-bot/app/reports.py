import html
import logging
from io import BytesIO
from datetime import datetime

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

from chat_context import resolve_group_id
from match_display import format_court_match

from database import (
    connect,
    get_fixtures,
    get_leaderboard,
    list_players,
    list_tournaments,
)

logger = logging.getLogger("pickleball_bot.reports")


def get_group_id(update):
    return resolve_group_id(update)


def short_name(value, width=14):
    value = str(value)
    if len(value) > width:
        return value[:width - 1] + "…"
    return value



def leaderboard_table(leaderboard, label="Player"):
    headers = ["#", label, "MP", "W-L", "PF", "PA", "GD", "Win%"]
    rows = [
        [
            str(p["rank"]), short_name(p["player"], 22 if label == "Team" else 14),
            str(p["mp"]), f'{p["w"]}-{p["l"]}', str(p["pf"]),
            str(p["pa"]), f'{p["gd"]:+d}', f'{p["win_pct"]:.1f}%',
        ]
        for p in leaderboard
    ]
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows))
        for i in range(len(headers))
    ]

    def line(values):
        return " ".join(
            str(value).ljust(widths[i]) for i, value in enumerate(values)
        ).rstrip()

    output = [line(headers), line(["-" * w for w in widths])]
    output.extend(line(row) for row in rows)
    return "<pre>" + html.escape("\n".join(output)) + "</pre>"


def match_results_table(fixtures, tournament_format=None):
    return "\n\n".join(
        format_court_match(
            match,
            tournament_format=tournament_format,
        )
        for match in fixtures
    )

def build_tournament_summary(group_id, code):
    tournament, fixtures = get_fixtures(group_id, code)

    if not tournament:
        raise ValueError("Tournament not found.")

    leaderboard = get_leaderboard(group_id, code)

    completed = [m for m in fixtures if m["status"] == "completed"]
    forfeited = [m for m in fixtures if m["status"] == "forfeited"]
    abandoned = [m for m in fixtures if m["status"] == "abandoned"]
    scheduled = [m for m in fixtures if m["status"] == "scheduled"]
    resolved = len(completed) + len(forfeited) + len(abandoned)

    lines = [
        "🏓 <b>TOURNAMENT REPORT</b>",
        f"<code>{html.escape(code.upper())}</code>",
        "",
        f"Status: <b>{html.escape(tournament['status'].upper())}</b>",
        f"Format: {html.escape(tournament['format'].replace('_', ' ').title())}",
        f"Scoring: {html.escape((tournament.get('scoring_type') or 'legacy').replace('_', ' ').title())}",
        f"Players/Teams: {len(leaderboard)}",
        f"Courts: {tournament['court_count']}",
        f"Points target: {tournament['points_target']}",
        f"Matches resolved: {resolved}/{len(fixtures)} "
        f"(Played: {len(completed)} · Forfeited: {len(forfeited)} "
        f"· Abandoned: {len(abandoned)} · Pending: {len(scheduled)})",
        "",
        "🏓 <b>MATCH RESULTS</b>",
        match_results_table(fixtures, tournament["format"]),
        "",
        "🏆 <b>" + ("TEAM" if tournament["format"] == "fixed_doubles" else "PLAYER") + " LEADERBOARD</b>",
        leaderboard_table(
            leaderboard,
            "Team" if tournament["format"] == "fixed_doubles" else "Player",
        ),
    ]

    if tournament["status"] == "abandoned":
        lines.extend([
            "",
            "🏁 <b>Tournament abandoned — no champion or runner-up declared.</b>",
        ])
    elif tournament["status"] == "completed" and leaderboard:
        lines.extend([
            "",
            f"🥇 <b>Champion: {html.escape(leaderboard[0]['player'])}</b>",
        ])
        if len(leaderboard) > 1:
            lines.append(
                f"🥈 Runner-up: {html.escape(leaderboard[1]['player'])}"
            )
    elif scheduled:
        lines.extend([
            "",
            f"⏳ Remaining matches: {len(scheduled)}",
        ])

    return "\n".join(lines)




def get_tournament_records(group_id, tournament_format=None):
    """
    Return completed-tournament participation and podium records by player ID.

    Tournament standings are read from the existing get_leaderboard() function.
    This function does not change or reproduce tournament tie-break rules.
    """
    with connect() as db:
        rows = db.execute("""
            SELECT
                t.tournament_id,
                t.tournament_code,
                t.format,
                tp.player_id,
                p.display_name
            FROM tournaments t
            JOIN tournament_players tp
              ON tp.tournament_id = t.tournament_id
            JOIN players p
              ON p.player_id = tp.player_id
            WHERE t.group_id = ?
              AND t.status = 'completed'
              AND (? IS NULL OR t.format = ?)
            ORDER BY t.tournament_id, p.display_name COLLATE NOCASE
        """, (group_id, tournament_format, tournament_format)).fetchall()

    tournaments = {}
    records = {}

    for row in rows:
        player_id = row["player_id"]
        records.setdefault(player_id, {
            "tournaments_played": 0,
            "championships": 0,
            "runner_up": 0,
            "third_place": 0,
            "championship_rate": 0.0,
        })

        tournament_id = row["tournament_id"]
        tournament = tournaments.setdefault(tournament_id, {
            "code": row["tournament_code"],
            "format": row["format"],
            "players": {},
        })
        tournament["players"][player_id] = row["display_name"]

    for tournament in tournaments.values():
        for player_id in tournament["players"]:
            records[player_id]["tournaments_played"] += 1

        try:
            standings = get_leaderboard(group_id, tournament["code"])
        except (ValueError, KeyError) as exc:
            logger.warning(
                "Could not read podium for completed tournament %s: %s",
                tournament["code"], exc,
            )
            continue

        name_to_id = {
            name: player_id
            for player_id, name in tournament["players"].items()
        }

        for standing in standings:
            rank = standing.get("rank")

            if rank not in (1, 2, 3):
                continue

            if tournament["format"] == "fixed_doubles":
                awarded_ids = standing.get("members", ())
            else:
                player_id = name_to_id.get(standing.get("player"))
                awarded_ids = (player_id,) if player_id is not None else ()

            for player_id in awarded_ids:
                if player_id not in records:
                    continue

                if rank == 1:
                    records[player_id]["championships"] += 1
                elif rank == 2:
                    records[player_id]["runner_up"] += 1
                elif rank == 3:
                    records[player_id]["third_place"] += 1

    for record in records.values():
        played = record["tournaments_played"]
        record["championship_rate"] = (
            record["championships"] * 100.0 / played if played else 0.0
        )
        record["runner_up_rate"] = (
            record["runner_up"] * 100.0 / played if played else 0.0
        )
        record["third_place_rate"] = (
            record["third_place"] * 100.0 / played if played else 0.0
        )

    return records


def rank_career_entries(entries, tournament_records):
    """
    Add tournament records and percentile-based career scores.

    Percentiles use mid-ranks. Equal values receive equal percentiles;
    a single player or an entirely tied group receives 50.
    """
    qualified = []
    emerging = []

    for entry in entries:
        record = tournament_records.get(entry["player_id"], {})
        entry.update({
            "tournaments_played": record.get("tournaments_played", 0),
            "championships": record.get("championships", 0),
            "runner_up": record.get("runner_up", 0),
            "third_place": record.get("third_place", 0),
            "championship_rate": record.get("championship_rate", 0.0),
            "runner_up_rate": record.get("runner_up", 0) * 100.0 / record["tournaments_played"] if record.get("tournaments_played") else 0.0,
            "third_place_rate": record.get("third_place", 0) * 100.0 / record["tournaments_played"] if record.get("tournaments_played") else 0.0,
        })

        if (
            entry["tournaments_played"] >= CAREER_MIN_TOURNAMENTS
            and entry["mp"] >= CAREER_MIN_MATCHES
        ):
            qualified.append(entry)
        else:
            entry.update({
                "championship_percentile": None,
                "runner_up_percentile": None,
                "third_place_percentile": None,
                "pd_percentile": None,
                "win_percentile": None,
                "career_score": None,
            })
            emerging.append(entry)

    def percentile(values, value):
        count = len(values)
        if not count:
            return 50.0

        less = sum(candidate < value for candidate in values)
        equal = sum(candidate == value for candidate in values)
        return 100.0 * (less + 0.5 * equal) / count

    championship_values = [
        entry["championship_rate"] for entry in qualified
    ]
    runner_values = [entry["runner_up_rate"] for entry in qualified]
    third_values = [entry["third_place_rate"] for entry in qualified]
    pd_values = [entry["gd_per_match"] for entry in qualified]
    win_values = [entry["win_pct"] for entry in qualified]

    for entry in qualified:
        t_score = percentile(
            championship_values, entry["championship_rate"]
        )
        runner_score = percentile(runner_values, entry["runner_up_rate"])
        third_score = percentile(third_values, entry["third_place_rate"])
        pd_score = percentile(pd_values, entry["gd_per_match"])
        win_score = percentile(win_values, entry["win_pct"])

        entry["championship_percentile"] = t_score
        entry["runner_up_percentile"] = runner_score
        entry["third_place_percentile"] = third_score
        entry["pd_percentile"] = pd_score
        entry["win_percentile"] = win_score
        entry["career_score"] = (
            t_score * 0.35
            + runner_score * 0.10
            + third_score * 0.05
            + pd_score * 0.30
            + win_score * 0.20
        )

    qualified.sort(key=lambda entry: (
        -entry["career_score"],
        entry["player"].casefold(),
    ))

    previous_score = None
    rank = 0
    for index, entry in enumerate(qualified, 1):
        score_key = round(entry["career_score"], 8)
        if score_key != previous_score:
            rank = index
        entry["rank"] = rank
        previous_score = score_key

    # Emerging players retain their existing order but get section-local ranks.
    for index, entry in enumerate(emerging, 1):
        entry["rank"] = index

    return qualified, emerging


def get_career_stats(
    group_id, include_inactive=False, tournament_format=None,
    before_tournament_id=None, through_tournament_id=None,
):
    if include_inactive:
        with connect() as db:
            players = [
                dict(row) for row in db.execute(
                    "SELECT player_id, display_name FROM players "
                    "WHERE group_id = ? ORDER BY display_name COLLATE NOCASE",
                    (group_id,),
                ).fetchall()
            ]
    else:
        players = list_players(group_id)

    # Each player appears once per match, including Singles.
    # Completed matches from completed or abandoned tournaments count.
    # Abandoned fixtures themselves are excluded by match_status below.
    with connect() as db:
        rows = db.execute("""
            WITH player_matches AS (
                SELECT m.match_id, m.player_a1 AS player_id,
                       CASE WHEN f.match_id IS NOT NULL THEN 0 ELSE m.score_a END AS scored,
                       CASE WHEN f.match_id IS NOT NULL THEN 0 ELSE m.score_b END AS conceded,
                       CASE WHEN f.match_id IS NOT NULL
                            THEN CASE WHEN f.forfeiting_side = 'B' THEN 1 ELSE 0 END
                            ELSE CASE WHEN m.score_a > m.score_b THEN 1 ELSE 0 END
                       END AS won,
                       t.tournament_id, COALESCE(t.completed_at, t.created_at) AS completed_at, t.group_id, t.status AS tournament_status, t.format,
                       m.status AS match_status
                FROM matches m
                JOIN tournaments t ON t.tournament_id = m.tournament_id
                LEFT JOIN match_forfeits f ON f.match_id = m.match_id

                UNION ALL

                SELECT m.match_id, m.player_a2,
                       CASE WHEN f.match_id IS NOT NULL THEN 0 ELSE m.score_a END,
                       CASE WHEN f.match_id IS NOT NULL THEN 0 ELSE m.score_b END,
                       CASE WHEN f.match_id IS NOT NULL
                            THEN CASE WHEN f.forfeiting_side = 'B' THEN 1 ELSE 0 END
                            ELSE CASE WHEN m.score_a > m.score_b THEN 1 ELSE 0 END
                       END,
                       t.tournament_id, COALESCE(t.completed_at, t.created_at), t.group_id, t.status, t.format, m.status
                FROM matches m
                JOIN tournaments t ON t.tournament_id = m.tournament_id
                LEFT JOIN match_forfeits f ON f.match_id = m.match_id

                UNION ALL

                SELECT m.match_id, m.player_b1,
                       CASE WHEN f.match_id IS NOT NULL THEN 0 ELSE m.score_b END,
                       CASE WHEN f.match_id IS NOT NULL THEN 0 ELSE m.score_a END,
                       CASE WHEN f.match_id IS NOT NULL
                            THEN CASE WHEN f.forfeiting_side = 'A' THEN 1 ELSE 0 END
                            ELSE CASE WHEN m.score_b > m.score_a THEN 1 ELSE 0 END
                       END,
                       t.tournament_id, COALESCE(t.completed_at, t.created_at), t.group_id, t.status, t.format, m.status
                FROM matches m
                JOIN tournaments t ON t.tournament_id = m.tournament_id
                LEFT JOIN match_forfeits f ON f.match_id = m.match_id

                UNION ALL

                SELECT m.match_id, m.player_b2,
                       CASE WHEN f.match_id IS NOT NULL THEN 0 ELSE m.score_b END,
                       CASE WHEN f.match_id IS NOT NULL THEN 0 ELSE m.score_a END,
                       CASE WHEN f.match_id IS NOT NULL
                            THEN CASE WHEN f.forfeiting_side = 'A' THEN 1 ELSE 0 END
                            ELSE CASE WHEN m.score_b > m.score_a THEN 1 ELSE 0 END
                       END,
                       t.tournament_id, COALESCE(t.completed_at, t.created_at), t.group_id, t.status, t.format, m.status
                FROM matches m
                JOIN tournaments t ON t.tournament_id = m.tournament_id
                LEFT JOIN match_forfeits f ON f.match_id = m.match_id
            )
            SELECT DISTINCT match_id, player_id, scored, conceded, won, format, tournament_id, completed_at
            FROM player_matches
            WHERE group_id = ?
              AND tournament_status IN ('completed', 'abandoned')
              AND match_status IN ('completed', 'forfeited')
              AND (? IS NULL OR format = ?)
              AND (
                  ? IS NULL OR
                  (completed_at, tournament_id) < (
                      SELECT COALESCE(completed_at, created_at), tournament_id
                      FROM tournaments WHERE tournament_id = ?
                  )
              )
              AND (
                  ? IS NULL OR
                  (completed_at, tournament_id) <= (
                      SELECT COALESCE(completed_at, created_at), tournament_id
                      FROM tournaments WHERE tournament_id = ?
                  )
              )
        """, (
            group_id, tournament_format, tournament_format,
            before_tournament_id, before_tournament_id,
            through_tournament_id, through_tournament_id,
        )).fetchall()

    formats = ("singles", "fixed_doubles", "americano_doubles")
    stats = {
        player["player_id"]: {
            "player_id": player["player_id"],
            "player": player["display_name"],
            "mp": 0, "w": 0, "l": 0, "pf": 0, "pa": 0,
            "formats": {
                fmt: {"mp": 0, "w": 0, "l": 0} for fmt in formats
            },
        }
        for player in players
    }

    for row in rows:
        entry = stats.get(row["player_id"])
        if entry is None:
            continue

        outcome = "w" if row["won"] else "l"
        entry["mp"] += 1
        entry[outcome] += 1
        entry["pf"] += row["scored"]
        entry["pa"] += row["conceded"]

        if row["format"] in entry["formats"]:
            entry["formats"][row["format"]]["mp"] += 1
            entry["formats"][row["format"]][outcome] += 1

    result = []
    for entry in stats.values():
        entry["gd"] = entry["pf"] - entry["pa"]
        entry["win_pct"] = (
            round(entry["w"] * 100 / entry["mp"], 1)
            if entry["mp"] else 0.0
        )
        entry["gd_per_match"] = (
            entry["gd"] / entry["mp"] if entry["mp"] else 0.0
        )
        result.append(entry)

    # Ranking: win percentage, wins, GD per match, total GD, points scored.
    result.sort(key=lambda x: (
        -x["win_pct"],
        -x["w"],
        -x["gd_per_match"],
        -x["gd"],
        -x["pf"],
        x["player"].casefold(),
    ))

    previous_key = None
    rank = 0
    for index, entry in enumerate(result, 1):
        key = (
            entry["win_pct"],
            entry["w"],
            entry["gd_per_match"],
            entry["gd"],
            entry["pf"],
        )
        if key != previous_key:
            rank = index
        entry["rank"] = rank
        previous_key = key

    return result







def career_records_tables(stats, tournament_records, group_id, min_matches=10):
    """Live career, scoring, dominance and recent-form tables."""
    players = sorted(stats, key=lambda x: x["player"].casefold())

    with connect() as db:
        matches = db.execute("""
            SELECT m.match_id, m.played_at, m.player_a1, m.player_a2,
                   m.player_b1, m.player_b2, m.score_a, m.score_b,
                   m.status, f.forfeiting_side
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            LEFT JOIN match_forfeits f ON f.match_id = m.match_id
            WHERE t.group_id = ?
              AND t.status IN ('completed', 'abandoned')
              AND m.status IN ('completed', 'forfeited')
            ORDER BY m.match_id
        """, (group_id,)).fetchall()

    data = {
        p["player_id"]: {
            "results": [], "played": [], "close_w": 0, "close_l": 0,
            "wins": [], "losses": [], "scores_15": 0,
        }
        for p in players
    }

    for match in matches:
        a_ids = set(x for x in (match["player_a1"], match["player_a2"]) if x)
        b_ids = set(x for x in (match["player_b1"], match["player_b2"]) if x)
        if not a_ids or not b_ids:
            continue

        forfeited = match["status"] == "forfeited"
        if forfeited:
            forfeiting = match["forfeiting_side"]
            a_won = forfeiting == "B"
        else:
            if match["score_a"] is None or match["score_b"] is None:
                continue
            a_won = match["score_a"] > match["score_b"]

        for side, ids in (("A", a_ids), ("B", b_ids)):
            if forfeited:
                won = a_won if side == "A" else not a_won
                scored = conceded = None
            else:
                won = a_won if side == "A" else not a_won
                scored = match["score_a"] if side == "A" else match["score_b"]
                conceded = match["score_b"] if side == "A" else match["score_a"]

            for player_id in ids:
                if player_id not in data:
                    continue
                item = data[player_id]
                result = "W" if won else "L"
                item["results"].append({
                    "result": result,
                    "played_at": match["played_at"] or "",
                    "match_id": match["match_id"],
                })

                if forfeited:
                    continue

                margin = scored - conceded
                played = {
                    "scored": scored, "conceded": conceded,
                    "won": won, "margin": margin,
                }
                item["played"].append(played)

                if scored >= 15:
                    item["scores_15"] += 1
                if abs(margin) <= 2:
                    if won:
                        item["close_w"] += 1
                    else:
                        item["close_l"] += 1
                if won:
                    item["wins"].append(played)
                else:
                    item["losses"].append(played)

    # Build chronological form and streaks.
    for item in data.values():
        item["results"].sort(
            key=lambda x: (x["played_at"], x["match_id"])
        )
        results = [x["result"] for x in item["results"]]

        best_streak = current_run = 0
        for result in results:
            if result == "W":
                current_run += 1
                best_streak = max(best_streak, current_run)
            else:
                current_run = 0
        item["best_streak"] = best_streak

        if results:
            latest = results[-1]
            count = 0
            for result in reversed(results):
                if result != latest:
                    break
                count += 1
            item["current_streak"] = f"{latest}{count}"
        else:
            item["current_streak"] = "—"

        recent = results[-10:]
        item["recent_w"] = recent.count("W")
        item["recent_l"] = recent.count("L")
        item["recent_pct"] = (
            item["recent_w"] * 100 / len(recent) if recent else None
        )

        played = item["played"]
        item["best_score"] = max(
            (m["scored"] for m in played), default=None
        )
        item["best_defence"] = min(
            (m["conceded"] for m in played), default=None
        )
        item["best_win_margin"] = max(
            (m["margin"] for m in item["wins"]), default=None
        )
        item["worst_loss_margin"] = max(
            (-m["margin"] for m in item["losses"]), default=None
        )
        item["pf_per_win"] = (
            sum(m["scored"] for m in item["wins"]) / len(item["wins"])
            if item["wins"] else None
        )
        item["pa_per_loss"] = (
            sum(m["conceded"] for m in item["losses"]) / len(item["losses"])
            if item["losses"] else None
        )
        close_total = item["close_w"] + item["close_l"]
        item["close_pct"] = (
            item["close_w"] * 100 / close_total if close_total else None
        )
        high_total = item["scores_15"]
        item["high_score_win_pct"] = (
            sum(1 for m in played if m["scored"] >= 15 and m["won"])
            * 100 / high_total if high_total else None
        )

    def podiums(player_id):
        record = tournament_records.get(player_id, {})
        return (
            record.get("championships", 0)
            + record.get("runner_up", 0)
            + record.get("third_place", 0)
        )

    # Record holders: ties are all marked.
    metrics = {
        "win_pct": ("max", lambda p: p["w"] / p["mp"] if p["mp"] >= min_matches else None),
        "wins": ("max", lambda p: p["w"]),
        "titles": ("max", lambda p: tournament_records.get(p["player_id"], {}).get("championships", 0)),
        "podiums": ("max", lambda p: podiums(p["player_id"])),
        "pf": ("max", lambda p: p["pf"]),
        "pa": ("max", lambda p: p["pa"]),
        "pf_average": ("max", lambda p: p["pf"] / p["mp"] if p["mp"] >= min_matches else None),
        "pa_average": ("min", lambda p: p["pa"] / p["mp"] if p["mp"] >= min_matches else None),
        "gd": ("max", lambda p: p["gd"]),
        "gd_average": ("max", lambda p: p["gd"] / p["mp"] if p["mp"] >= min_matches else None),
        "mp": ("max", lambda p: p["mp"]),
        "best_streak": ("max", lambda p: data[p["player_id"]]["best_streak"]),
        "best_score": ("max", lambda p: data[p["player_id"]]["best_score"]),
        "best_defence": ("min", lambda p: data[p["player_id"]]["best_defence"]),
        "scores_15": ("max", lambda p: data[p["player_id"]]["scores_15"]),
        "pf_per_win": ("max", lambda p: data[p["player_id"]]["pf_per_win"]),
        "pa_per_loss": ("min", lambda p: data[p["player_id"]]["pa_per_loss"]),
        "best_win_margin": ("max", lambda p: data[p["player_id"]]["best_win_margin"]),
        "worst_loss_margin": ("max", lambda p: data[p["player_id"]]["worst_loss_margin"]),
        "close_pct": ("max", lambda p: data[p["player_id"]]["close_pct"]),
    }

    holders = {}
    for key, (direction, getter) in metrics.items():
        values = [(getter(p), p) for p in players]
        values = [(v, p) for v, p in values if v is not None]
        if not values:
            holders[key] = set()
            continue
        best = (max if direction == "max" else min)(v for v, _ in values)
        holders[key] = {
            p["player_id"] for v, p in values if v == best
        }

    def mark(player, key, value):
        if value is None:
            return "—"
        return f"{value}*" if player["player_id"] in holders.get(key, set()) else str(value)

    def table(headers, rows):
        if not rows:
            return "<pre>No player data yet.</pre>"
        widths = [
            max(len(str(headers[i])), *(len(str(r[i])) for r in rows))
            for i in range(len(headers))
        ]

        def render(row):
            return "  ".join(
                str(v).ljust(widths[i]) for i, v in enumerate(row)
            ).rstrip()

        output = [
            render(headers),
            render(["-" * w for w in widths]),
        ]
        output.extend(render(row) for row in rows)
        return "<pre>" + html.escape("\n".join(output)) + "</pre>"

    def name(p):
        return short_name(p["player"], 9)

    winning = []
    scoring = []
    dominance = []
    form = []

    for p in players:
        x = data[p["player_id"]]
        mp = p["mp"]
        played = x["played"]
        pct = p["w"] * 100 / mp if mp else None
        pf_avg = p["pf"] / mp if mp >= min_matches else None
        pa_avg = p["pa"] / mp if mp >= min_matches else None
        gd_avg = p["gd"] / mp if mp >= min_matches else None
        rec = tournament_records.get(p["player_id"], {})

        winning.append((
            pct if pct is not None else -1,
            [
                name(p),
                mark(p, "win_pct", f"{pct:.1f}%" if pct is not None else None),
                f'{p["w"]}-{p["l"]}',
                mark(p, "titles", rec.get("championships", 0)),
                mark(p, "podiums", podiums(p["player_id"])),
                mark(p, "best_streak", x["best_streak"]),
                x["current_streak"],
            ],
        ))

        scoring.append((
            p["gd"],
            [
                name(p),
                mark(p, "pf", p["pf"]),
                mark(p, "pa", p["pa"]),
                f'{p["gd"]:+d}', 
                mark(p, "pf_average", f"{pf_avg:.1f}" if pf_avg is not None else None),
                mark(p, "pa_average", f"{pa_avg:.1f}" if pa_avg is not None else None),
                mark(p, "pf_per_win", f'{x["pf_per_win"]:.1f}' if x["pf_per_win"] is not None else None),
                mark(p, "pa_per_loss", f'{x["pa_per_loss"]:.1f}' if x["pa_per_loss"] is not None else None),
                mark(p, "best_score", x["best_score"]),
                mark(p, "best_defence", x["best_defence"]),
                mark(p, "scores_15", x["scores_15"]),
            ],
        ))

        dominance.append((
            p["gd"],
            [
                name(p),
                mark(p, "gd", f'{p["gd"]:+d}'),
                mark(p, "gd_average", f"{gd_avg:+.2f}" if gd_avg is not None else None),
                mark(p, "best_win_margin", x["best_win_margin"]),
                mark(p, "worst_loss_margin", x["worst_loss_margin"]),
                f'{x["close_w"]}-{x["close_l"]}',
                mark(p, "close_pct", f'{x["close_pct"]:.1f}%' if x["close_pct"] is not None else None),
            ],
        ))

        form.append((
            x["recent_pct"] if x["recent_pct"] is not None else -1,
            [
                name(p),
                f'{x["recent_w"]}-{x["recent_l"]}',
                f'{x["recent_pct"]:.1f}%' if x["recent_pct"] is not None else "—",
                x["current_streak"],
            ],
        ))

    winning.sort(key=lambda x: (-x[0], x[1][0].casefold()))
    scoring.sort(key=lambda x: (-x[0], x[1][0].casefold()))
    dominance.sort(key=lambda x: (-x[0], x[1][0].casefold()))
    form.sort(key=lambda x: (-x[0], x[1][0].casefold()))

    # Compact all-time standings, using the tournament standings style.
    career_standings = sorted(
        players,
        key=lambda p: (
            -(p["w"] / p["mp"] if p["mp"] else 0),
            -p["w"],
            -(p["gd"] / p["mp"] if p["mp"] else 0),
            -p["gd"],
        ),
    )

    standings_rows = []
    for rank, p in enumerate(career_standings, 1):
        mp = p["mp"]
        win_pct = p["w"] * 100 / mp if mp else 0
        standings_rows.append([
            str(rank),
            short_name(p["player"], 9),
            str(mp),
            f'{p["w"]}-{p["l"]}',
            str(p["pf"]),
            str(p["pa"]),
            f'{p["gd"]:+d}',
            f"{win_pct:.1f}%",
        ])

    def make_table(headers, rows):
        rows = [[str(value) for value in row] for row in rows]
        widths = [
            max(len(str(header)), *(len(row[i]) for row in rows))
            for i, header in enumerate(headers)
        ]

        def render(row):
            return "  ".join(
                str(value).ljust(widths[i])
                for i, value in enumerate(row)
            ).rstrip()

        return "<pre>" + "\n".join(
            [render(headers), render(["-" * width for width in widths])]
            + [render(row) for row in rows]
        ) + "</pre>"

    # Medal tally: Olympic ordering, including players with zero medals.
    medals = []
    for p in players:
        rec = tournament_records.get(p["player_id"], {})
        gold = rec.get("championships", 0)
        silver = rec.get("runner_up", 0)
        bronze = rec.get("third_place", 0)
        medals.append((
            (-gold, -silver, -bronze, p["player"].casefold()),
            [name(p), gold, silver, bronze, gold + silver + bronze],
        ))
    medals.sort(key=lambda item: item[0])

    # Career match performance.
    performance = []
    for p in players:
        x = data[p["player_id"]]
        mp = p["mp"]
        pct = p["w"] * 100 / mp if mp else None
        performance.append((
            (
                -(pct if pct is not None else -1),
                -p["w"],
                p["player"].casefold(),
            ),
            [
                name(p),
                mp,
                f'{p["w"]}-{p["l"]}',
                mark(p, "win_pct", f"{pct:.1f}%" if pct is not None else None),
                x["current_streak"],
            ],
        ))
    performance.sort(key=lambda item: item[0])

    output = ["🏅 <b>TOURNAMENT MEDALS</b>"]
    output.append(make_table(
        ["Player", "Gold", "Silver", "Bronze", "Podiums"],
        [row for _, row in medals],
    ))
    output.append("<i>Completed tournaments only.</i>")

    output.extend(["", "🏆 <b>MATCH PERFORMANCE</b>"])
    output.append(make_table(
        ["Player", "MP", "W-L", "Win%", "Streak"],
        [row for _, row in performance],
    ))
    output.append("<i>Forfeits count in W-L and streaks.</i>")

    output.extend(["", "🎯 <b>SCORING STATISTICS</b>"])
    output.append(make_table(
        ["Player", "PF", "PA", "PD"],
        [[row[0], row[1], row[2], row[3]] for _, row in scoring],
    ))
    output.append("<i>* = career record holder. Forfeits are excluded.</i>")

    output.extend(["", "🔥 <b>RECENT FORM · LAST 10</b>"])
    output.append(make_table(
        ["Player", "W-L", "Win%", "Streak"],
        [row for _, row in form],
    ))

    return output


def career_leaderboard_table(entries, own_player_id=None):
    blocks = []

    for player in entries:
        rank = player["rank"]
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, f"{rank}.")
        name = html.escape(player["player"])

        if own_player_id is not None and player.get("player_id") == own_player_id:
            name = "👤 " + name

        score = (
            f'{player["career_score"]:.1f}/100'
            if player.get("career_score") is not None else "Emerging"
        )
        titles = (
            f'{player["championships"]}/{player["tournaments_played"]}'
            f' ({player["championship_rate"]:.1f}%)'
        )
        runner_up = (
            f'{player["runner_up"]}/{player["tournaments_played"]}'
            f' ({player["runner_up_rate"]:.1f}%)'
        )
        third_place = (
            f'{player["third_place"]}/{player["tournaments_played"]}'
            f' ({player["third_place_rate"]:.1f}%)'
        )

        blocks.append(
            f'{medal} <b>{name}</b> · <b>{score}</b>\n'
            f'🏆 Titles {titles}\n'
            f'🥈 Runner-up {runner_up}\n'
            f'🥉 Third {third_place}\n'
            f'🎾 MP {player["mp"]} · W-L {player["w"]}-{player["l"]}'
            f' · Win {player["win_pct"]:.1f}%\n'
            f'📊 PF {player["pf"]} · PA {player["pa"]}'
            f' · GD {player["gd"]:+d} · GD/M {player["gd_per_match"]:+.2f}'
        )

    return "\n\n".join(blocks)



CAREER_VIEWS = {
    "overall": ("Overall", None),
    "americano": ("Americano", "americano_doubles"),
    "fixed_doubles": ("Fixed Doubles", "fixed_doubles"),
    "singles": ("Singles", "singles"),
}
CAREER_MIN_MATCHES = 10
CAREER_MIN_TOURNAMENTS = 3


def career_stats_keyboard(view):
    labels = {
        "overall": "Overall",
        "americano": "Americano",
        "fixed_doubles": "Fixed Doubles",
        "singles": "Singles",
    }
    buttons = []
    for key in ("overall", "americano", "fixed_doubles", "singles"):
        prefix = "✓ " if key == view else ""
        buttons.append(
            InlineKeyboardButton(
                prefix + labels[key],
                callback_data=f"career:{key}",
            )
        )

    return InlineKeyboardMarkup([
        buttons[:2],
        buttons[2:],
    ])



def career_stats_message(group_id, view, telegram_user_id=None):
    if view not in CAREER_VIEWS:
        view = "overall"

    title, tournament_format = CAREER_VIEWS[view]
    stats = get_career_stats(
        group_id, tournament_format=tournament_format
    )
    records = get_tournament_records(
        group_id, tournament_format=tournament_format
    )
    qualified, emerging = rank_career_entries(stats, records)

    own_player_id = None
    with connect() as db:
        if telegram_user_id is not None:
            own = db.execute(
                "SELECT player_id FROM players "
                "WHERE group_id = ? AND telegram_user_id = ?",
                (group_id, telegram_user_id),
            ).fetchone()
            if own:
                own_player_id = own["player_id"]

        tournament_count = db.execute(
            "SELECT COUNT(*) FROM tournaments "
            "WHERE group_id = ? AND status = 'completed' "
            "AND (? IS NULL OR format = ?)",
            (group_id, tournament_format, tournament_format),
        ).fetchone()[0]

    lines = [
        f"🏆 <b>ALL-TIME {html.escape(title.upper())} LEADERBOARD</b>",
        "",
        f"Qualification: {CAREER_MIN_TOURNAMENTS} completed tournaments "
        f"+ {CAREER_MIN_MATCHES} completed matches",
        "Career score: Titles 35% · Runner-up 10% · Third 5% · PD/M 30% · Match win% 20%",
        "T% / R% / 3rd% / PD% / M% are component percentiles (0–100)",
        f"Tournaments: {tournament_count} completed",
        f"Players: {len(qualified)} qualified · {len(emerging)} emerging",
        f"Updated: {datetime.now().astimezone().strftime('%d %b %Y, %I:%M %p')}",
        "",
        "🏅 <b>QUALIFIED PLAYERS</b>",
        "",
    ]

    if qualified:
        lines.append(career_leaderboard_table(qualified, own_player_id))
    else:
        lines.append("No players have qualified yet.")

    lines.extend(["", "🌱 <b>EMERGING PLAYERS</b>", ""])

    if emerging:
        lines.append(career_leaderboard_table(emerging, own_player_id))
    else:
        lines.append("No emerging players.")

    lines.extend([
        "",
        "<i>👤 = Your player profile · PD = Points For − Points Against · "
        "PD/M = average point differential per match.</i>",
        "<i>Completed matches from completed and abandoned tournaments count. Abandoned tournaments award no titles.</i>",
    ])

    return "\n".join(lines), career_stats_keyboard(view)



def get_doubles_partnership_awards(group_id, min_matches=3):
    """Calculate group-wide doubles partnership awards from completed results."""
    with connect() as db:
        rows = db.execute("""
            SELECT
                m.player_a1, m.player_a2, m.player_b1, m.player_b2,
                m.score_a, m.score_b,
                a.display_name AS a1_name,
                b.display_name AS a2_name,
                c.display_name AS b1_name,
                d.display_name AS b2_name
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE t.group_id = ?
              AND t.format IN ('americano_doubles', 'fixed_doubles')
              AND t.status IN ('completed', 'abandoned')
              AND COALESCE(t.is_simulation, 0) = 0
              AND m.status = 'completed'
              AND m.score_a IS NOT NULL
              AND m.score_b IS NOT NULL
            ORDER BY m.match_id
        """, (group_id,)).fetchall()

    totals = {}

    for match in rows:
        side_a = (match["player_a1"], match["player_a2"])
        side_b = (match["player_b1"], match["player_b2"])

        for ids, names, scored, conceded in (
            (
                side_a,
                (match["a1_name"], match["a2_name"]),
                match["score_a"],
                match["score_b"],
            ),
            (
                side_b,
                (match["b1_name"], match["b2_name"]),
                match["score_b"],
                match["score_a"],
            ),
        ):
            if ids[0] == ids[1]:
                continue

            key = tuple(sorted(ids))
            name_by_id = dict(zip(ids, names))
            ordered_names = [name_by_id[player_id] for player_id in key]

            item = totals.setdefault(key, {
                "player_ids": key,
                "player_names": ordered_names,
                "duo": " & ".join(ordered_names),
                "mp": 0,
                "w": 0,
                "l": 0,
                "pf": 0,
                "pa": 0,
                "gd": 0,
            })

            item["mp"] += 1
            item["w"] += int(scored > conceded)
            item["l"] += int(scored < conceded)
            item["pf"] += scored
            item["pa"] += conceded
            item["gd"] += scored - conceded

    qualified = []
    for item in totals.values():
        if item["mp"] < min_matches:
            continue

        item["win_pct"] = round(item["w"] * 100 / item["mp"], 1)
        item["gd_per_match"] = round(item["gd"] / item["mp"], 2)
        qualified.append(item)

    best = sorted(
        qualified,
        key=lambda item: (
            -item["win_pct"],
            -item["gd_per_match"],
            -item["mp"],
            -item["gd"],
            item["duo"].casefold(),
        ),
    )[:3]

    toughest = sorted(
        qualified,
        key=lambda item: (
            item["win_pct"],
            item["gd_per_match"],
            -item["mp"],
            item["gd"],
            item["duo"].casefold(),
        ),
    )[:3]

    return {
        "qualified": qualified,
        "best": best,
        "toughest": toughest,
        "min_matches": min_matches,
    }



def get_player_partnership_stats(group_id, player_id):
    """Completed Americano and Fixed Doubles records for one player."""
    with connect() as db:
        matches = db.execute("""
            SELECT m.*, a.display_name AS a1, b.display_name AS a2,
                   c.display_name AS b1, d.display_name AS b2
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE t.group_id = ?
              AND t.format IN ('americano_doubles', 'fixed_doubles')
              AND t.status IN ('completed', 'abandoned')
              AND COALESCE(t.is_simulation, 0) = 0
              AND m.status = 'completed'
              AND m.score_a IS NOT NULL AND m.score_b IS NOT NULL
              AND ? IN (m.player_a1, m.player_a2, m.player_b1, m.player_b2)
        """, (group_id, player_id)).fetchall()

    totals = {}
    for m in matches:
        if player_id in (m["player_a1"], m["player_a2"]):
            partner_id = m["player_a2"] if m["player_a1"] == player_id else m["player_a1"]
            partner = m["a2"] if m["player_a1"] == player_id else m["a1"]
            scored, conceded = m["score_a"], m["score_b"]
        else:
            partner_id = m["player_b2"] if m["player_b1"] == player_id else m["player_b1"]
            partner = m["b2"] if m["player_b1"] == player_id else m["b1"]
            scored, conceded = m["score_b"], m["score_a"]

        if partner_id == player_id:
            continue
        x = totals.setdefault(partner_id, {
            "partner_id": partner_id, "partner": partner,
            "mp": 0, "w": 0, "l": 0, "pf": 0, "pa": 0, "gd": 0,
        })
        x["mp"] += 1
        x["w"] += int(scored > conceded)
        x["l"] += int(scored < conceded)
        x["pf"] += scored
        x["pa"] += conceded
        x["gd"] += scored - conceded

    result = list(totals.values())
    for x in result:
        x["win_pct"] = round(x["w"] * 100 / x["mp"], 1)
    result.sort(key=lambda x: (-x["gd"], -x["win_pct"], -x["mp"], x["partner"].casefold()))
    return result

def get_americano_partner_stats(group_id, player_id):
    """Return completed Americano partnership statistics for one player."""
    with connect() as db:
        matches = db.execute("""
            SELECT
                m.player_a1, m.player_a2, m.player_b1, m.player_b2,
                m.score_a, m.score_b,
                a.display_name AS a1_name,
                b.display_name AS a2_name,
                c.display_name AS b1_name,
                d.display_name AS b2_name
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE t.group_id = ?
              AND t.format = 'americano_doubles'
              AND t.status IN ('completed', 'abandoned')
              AND m.status = 'completed'
              AND ? IN (
                  m.player_a1, m.player_a2,
                  m.player_b1, m.player_b2
              )
            ORDER BY m.match_id
        """, (group_id, player_id)).fetchall()

    totals = {}

    for match in matches:
        side_a = (match["player_a1"], match["player_a2"])
        side_b = (match["player_b1"], match["player_b2"])

        if player_id in side_a:
            partner_id = (
                side_a[1] if side_a[0] == player_id else side_a[0]
            )
            partner_name = (
                match["a2_name"] if side_a[0] == player_id
                else match["a1_name"]
            )
            scored, conceded = match["score_a"], match["score_b"]
        else:
            partner_id = (
                side_b[1] if side_b[0] == player_id else side_b[0]
            )
            partner_name = (
                match["b2_name"] if side_b[0] == player_id
                else match["b1_name"]
            )
            scored, conceded = match["score_b"], match["score_a"]

        if partner_id == player_id or scored is None or conceded is None:
            continue

        item = totals.setdefault(partner_id, {
            "partner_id": partner_id,
            "partner": partner_name,
            "mp": 0,
            "w": 0,
            "l": 0,
            "pf": 0,
            "pa": 0,
            "gd": 0,
        })

        item["mp"] += 1
        item["w"] += int(scored > conceded)
        item["l"] += int(scored < conceded)
        item["pf"] += scored
        item["pa"] += conceded
        item["gd"] += scored - conceded

    result = list(totals.values())
    for item in result:
        item["win_pct"] = round(item["w"] * 100 / item["mp"], 1)

    result.sort(
        key=lambda item: (
            -item["mp"],
            -item["gd"],
            item["partner"].casefold(),
        )
    )
    return result



def get_americano_opponent_stats(group_id, player_id):
    """Return individual head-to-head records from completed Americano matches."""
    with connect() as db:
        matches = db.execute("""
            SELECT
                m.player_a1, m.player_a2, m.player_b1, m.player_b2,
                m.score_a, m.score_b,
                a.display_name AS a1_name,
                b.display_name AS a2_name,
                c.display_name AS b1_name,
                d.display_name AS b2_name
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE t.group_id = ?
              AND t.format = 'americano_doubles'
              AND t.status IN ('completed', 'abandoned')
              AND m.status = 'completed'
              AND ? IN (
                  m.player_a1, m.player_a2,
                  m.player_b1, m.player_b2
              )
              AND m.score_a IS NOT NULL
              AND m.score_b IS NOT NULL
            ORDER BY m.match_id
        """, (group_id, player_id)).fetchall()

    totals = {}

    for match in matches:
        side_a = (match["player_a1"], match["player_a2"])
        side_b = (match["player_b1"], match["player_b2"])

        if player_id in side_a:
            opponents = (
                (side_b[0], match["b1_name"]),
                (side_b[1], match["b2_name"]),
            )
            scored, conceded = match["score_a"], match["score_b"]
        else:
            opponents = (
                (side_a[0], match["a1_name"]),
                (side_a[1], match["a2_name"]),
            )
            scored, conceded = match["score_b"], match["score_a"]

        if scored == conceded:
            continue

        for opponent_id, opponent_name in opponents:
            if opponent_id == player_id:
                continue

            item = totals.setdefault(opponent_id, {
                "opponent_id": opponent_id,
                "opponent": opponent_name,
                "mp": 0,
                "w": 0,
                "l": 0,
            })
            item["mp"] += 1
            item["w"] += int(scored > conceded)
            item["l"] += int(scored < conceded)

    result = list(totals.values())
    for item in result:
        item["win_pct"] = round(item["w"] * 100 / item["mp"], 1)
        item["loss_pct"] = round(item["l"] * 100 / item["mp"], 1)

    result.sort(
        key=lambda item: (
            -item["mp"],
            -item["w"],
            item["opponent"].casefold(),
        )
    )
    return result


def _player_stats_table(headers, rows):
    """Render compact, consistently aligned player-stat rows for Telegram."""
    widths = [
        max(len(str(headers[i])), *(len(str(row[i])) for row in rows))
        for i in range(len(headers))
    ]

    def render(values):
        return "  ".join(
            str(value).ljust(widths[i])
            for i, value in enumerate(values)
        ).rstrip()

    content = [
        render(headers),
        render(["─" * width for width in widths]),
    ]
    content.extend(render(row) for row in rows)
    return "<pre>" + html.escape("\n".join(content)) + "</pre>"


def format_americano_partner_performance(partner_stats, opponent_stats):
    """Format Americano partner and opponent records as aligned tables."""
    lines = [
        "<b>🤝 PARTNER PERFORMANCE · AMERICANO</b>",
        "",
        "<b>🏆 TOP 3 BEST PARTNERS</b>",
    ]

    # Retain the existing minimum of two matches for partner comparisons.
    eligible = [item for item in partner_stats if item["mp"] >= 2]

    best = sorted(
        eligible,
        key=lambda item: (
            -item["win_pct"], -item["mp"], -item["gd"],
            item["partner"].casefold(),
        ),
    )[:3]

    if best:
        rows = [
            [
                str(i), short_name(item["partner"], 16),
                str(item["mp"]), f'{item["w"]}-{item["l"]}',
                f'{item["win_pct"]:.1f}%', f'{item["gd"]:+d}',
            ]
            for i, item in enumerate(best, 1)
        ]
        lines.append(_player_stats_table(
            ["#", "Partner", "MP", "W-L", "Win%", "GD"], rows
        ))
    else:
        lines.append("<i>Not enough matches together (minimum 2).</i>")

    lines.extend(["", "<b>🔻 TOP 3 TOUGHEST PARTNERSHIPS</b>"])

    worst = sorted(
        eligible,
        key=lambda item: (
            item["win_pct"], -item["mp"], item["gd"],
            item["partner"].casefold(),
        ),
    )[:3]

    if worst:
        rows = [
            [
                str(i), short_name(item["partner"], 16),
                str(item["mp"]), f'{item["w"]}-{item["l"]}',
                f'{item["win_pct"]:.1f}%', f'{item["gd"]:+d}',
            ]
            for i, item in enumerate(worst, 1)
        ]
        lines.append(_player_stats_table(
            ["#", "Partner", "MP", "W-L", "Win%", "GD"], rows
        ))
    else:
        lines.append("<i>Not enough matches together (minimum 2).</i>")

    lines.extend([
        "",
        "<b>⚔️ OPPONENT ANALYSIS · INDIVIDUAL</b>",
        "",
        "<b>🏆 MOST WINS AGAINST</b>",
    ])

    opponents = [item for item in opponent_stats if item["mp"] > 0]

    # Rank by win percentage, not raw number of wins.
    most_wins = sorted(
        (item for item in opponents if item["w"] > 0),
        key=lambda item: (
            -item["win_pct"], -item["mp"], -item["w"],
            item["opponent"].casefold(),
        ),
    )[:3]

    if most_wins:
        rows = [
            [
                str(i), short_name(item["opponent"], 16),
                str(item["mp"]), f'{item["w"]}-{item["l"]}',
                f'{item["win_pct"]:.1f}%',
            ]
            for i, item in enumerate(most_wins, 1)
        ]
        lines.append(_player_stats_table(
            ["#", "Opponent", "MP", "W-L", "Win%"], rows
        ))
    else:
        lines.append("<i>No Americano wins recorded against opponents yet.</i>")

    lines.extend(["", "<b>🔻 MOST LOSSES AGAINST</b>"])

    # Rank independently by loss percentage, not raw number of losses.
    most_losses = sorted(
        (item for item in opponents if item["l"] > 0),
        key=lambda item: (
            -item.get("loss_pct", round(item["l"] * 100 / item["mp"], 1)),
            -item["mp"], -item["l"], item["opponent"].casefold(),
        ),
    )[:3]

    if most_losses:
        rows = [
            [
                str(i), short_name(item["opponent"], 16),
                str(item["mp"]), f'{item["w"]}-{item["l"]}',
                f'{item.get("loss_pct", round(item["l"] * 100 / item["mp"], 1)):.1f}%',
            ]
            for i, item in enumerate(most_losses, 1)
        ]
        lines.append(_player_stats_table(
            ["#", "Opponent", "MP", "W-L", "Loss%"], rows
        ))
    else:
        lines.append("<i>No Americano losses recorded against opponents yet.</i>")

    return lines

def get_player_match_history(group_id, player_id):
    with connect() as db:
        matches = db.execute("""
            SELECT m.*, t.tournament_code, t.format,
                   a.display_name AS team_a1, b.display_name AS team_a2,
                   c.display_name AS team_b1, d.display_name AS team_b2
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE t.group_id = ? AND m.status = 'completed'
            ORDER BY m.match_id
        """, (group_id,)).fetchall()

    history = []
    for m in matches:
        side_a = {m["player_a1"], m["player_a2"]}
        side_b = {m["player_b1"], m["player_b2"]}

        if player_id in side_a:
            own_ids = side_a
            own_names = {
                m["player_a1"]: m["team_a1"], m["player_a2"]: m["team_a2"]
            }
            opponents = [m["team_b1"], m["team_b2"]]
            scored, conceded = m["score_a"], m["score_b"]
        elif player_id in side_b:
            own_ids = side_b
            own_names = {
                m["player_b1"]: m["team_b1"], m["player_b2"]: m["team_b2"]
            }
            opponents = [m["team_a1"], m["team_a2"]]
            scored, conceded = m["score_b"], m["score_a"]
        else:
            continue

        partner_ids = own_ids - {player_id}
        partner = own_names[next(iter(partner_ids))] if partner_ids else None

        if m["format"] == "singles":
            partner = None
            opponents = opponents[:1]

        history.append({
            "tournament_code": m["tournament_code"],
            "format": m["format"],
            "match_number": m["match_number"],
            "partner": partner,
            "opponents": list(dict.fromkeys(opponents)),
            "scored": scored,
            "conceded": conceded,
            "result": "W" if scored > conceded else "L",
            "played_at": m["played_at"] or "Date unavailable",
        })
    return history


async def playerstats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group_id(update)
    if group_id is None:
        await update.effective_message.reply_text("Use this command in your group.")
        return
    if not context.args:
        await update.effective_message.reply_text(
            "Usage: /playerstats PLAYER_NAME"
        )
        return

    requested = " ".join(context.args).strip().casefold()
    players = list_players(group_id)
    exact = [
        p for p in players if p["display_name"].casefold() == requested
    ]
    matches = exact or [
        p for p in players if requested in p["display_name"].casefold()
    ]

    if not matches:
        await update.effective_message.reply_text(
            "No registered player matches that name."
        )
        return
    if len(matches) > 1:
        names = "\n".join("• " + html.escape(p["display_name"]) for p in matches)
        await update.effective_message.reply_text(
            "Multiple players match. Please use the full name:\n" + names,
            parse_mode="HTML",
        )
        return

    player = matches[0]
    career = next(
        (x for x in get_career_stats(group_id)
         if x["player"] == player["display_name"]),
        None,
    )
    if career is None:
        await update.effective_message.reply_text("Player statistics unavailable.")
        return

    player_id = player["player_id"]
    history = get_player_match_history(group_id, player_id)
    tournament_record = get_tournament_records(group_id).get(
        player_id,
        {
            "tournaments_played": 0,
            "championships": 0,
            "runner_up": 0,
            "third_place": 0,
            "championship_rate": 0.0,
        },
    )

    labels = {
        "singles": "Singles",
        "fixed_doubles": "Fixed Doubles",
        "americano_doubles": "Americano",
    }

    recent_form = "".join(
        "🟢" if item["result"] == "W" else "🔴"
        for item in history[-5:]
    ) or "—"

    medals = (
        "🥇" * tournament_record["championships"]
        + (" " if tournament_record["championships"] and tournament_record["runner_up"] else "")
        + "🥈" * tournament_record["runner_up"]
        + (" " if (tournament_record["championships"] or tournament_record["runner_up"]) and tournament_record["third_place"] else "")
        + "🥉" * tournament_record["third_place"]
    ) or "—"

    format_rows = ["Format          MP    W-L"]
    for fmt, label in labels.items():
        item = career["formats"][fmt]
        format_rows.append(
            f"{label:<14} {item['mp']:>3}   {item['w']}-{item['l']}"
        )

    recent_matches = list(reversed(history[-5:]))
    recent_rows = ["Result   Score   Match"]
    for item in recent_matches:
        result_icon = "🟢" if item["result"] == "W" else "🔴"
        score = f"{item['scored']}-{item['conceded']}"
        match_number = str(item["match_number"] or "—")
        recent_rows.append(
            f"{result_icon:<6} {score:>5}   {match_number:>3}"
        )

    lines = [
        f"👤 <b>{html.escape(player['display_name'].upper())}</b> · Active",
        "",
        "🏆 <b>CAREER</b>",
        "<pre>"
        f"Win Rate    {career['win_pct']:.1f}%\n"
        f"Record      {career['w']}W–{career['l']}L ({career['mp']} MP)\n"
        f"Points      {career['pf']}–{career['pa']}\n"
        f"PD          {career['gd']:+d}\n"
        f"Form        {recent_form}"
        "</pre>",
        "",
        "🏅 <b>TOURNAMENT PODIUMS</b>",
        medals,
        f"{tournament_record['tournaments_played']} tournaments · "
        f"{tournament_record['championship_rate']:.1f}% title rate",
        "",
        "🎾 <b>FORMAT RECORD</b>",
        "<pre>" + "\n".join(format_rows) + "</pre>",
        "",
        f"📋 <b>RECENT MATCHES</b> · {len(recent_matches)}/{career['mp']}",
        "<pre>" + "\n".join(recent_rows) + "</pre>",
    ]

    if history:
        lines.extend(["", f"<i>{html.escape(history[-1]['tournament_code'])}</i>"])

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
            f"🕒 Full match history ({len(history)})",
            callback_data=f"dash:matchhistory:{player_id}:0",
        )],
        [InlineKeyboardButton(
            "👥 Player directory",
            callback_data="dash:players:0",
        )],
        [InlineKeyboardButton(
            "🏠 Dashboard",
            callback_data="dash:home",
        )],
    ])

    await update.effective_message.reply_text(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=keyboard,
    )


async def summary_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group_id(update)
    if group_id is None:
        await update.effective_message.reply_text("Use this command in your group.")
        return

    if len(context.args) != 1:
        await update.effective_message.reply_text(
            "Usage: /summary TOURNAMENT_CODE"
        )
        return

    try:
        report = build_tournament_summary(group_id, context.args[0])
        await update.effective_message.reply_text(
            report, parse_mode="HTML"
        )
    except ValueError as exc:
        await update.effective_message.reply_text(f"❌ {exc}")
    except Exception:
        logger.exception("Tournament summary failed")
        await update.effective_message.reply_text("Unable to generate summary.")


async def history_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group_id(update)
    if group_id is None:
        await update.effective_message.reply_text("Use this command in your group.")
        return

    tournaments = list_tournaments(group_id)
    ended = [
        t for t in tournaments
        if t["status"] in ("completed", "abandoned")
    ]

    if not ended:
        await update.effective_message.reply_text(
            "No completed or abandoned tournaments yet."
        )
        return

    lines = ["🏆 <b>TOURNAMENT HISTORY</b>", ""]
    for t in ended:
        lines.append(f"<b>{html.escape(t['tournament_code'])}</b>")

        if t["status"] == "abandoned":
            lines.append("🏁 Abandoned · No champion declared")
        else:
            board = get_leaderboard(group_id, t["tournament_code"])
            champion = board[0]["player"] if board else "Unknown"
            lines.append(f"🏆 Champion: {html.escape(champion)}")

        lines.extend([
            f"{t['player_count']} players · {t['match_count']} matches",
            f"Ended: {html.escape(t['completed_at'] or 'Date unavailable')}",
            "",
        ])

    await update.effective_message.reply_text(
        "\n".join(lines), parse_mode="HTML"
    )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group_id(update)
    if group_id is None:
        await update.effective_message.reply_text(
            "Use this command in your group."
        )
        return

    view = context.args[0].lower() if context.args else "overall"
    if len(context.args) > 1 or view not in CAREER_VIEWS:
        await update.effective_message.reply_text(
            "Usage: /stats [overall|americano|fixed_doubles|singles]"
        )
        return

    message, keyboard = career_stats_message(
        group_id, view,
        update.effective_user.id if update.effective_user else None,
    )
    await update.effective_message.reply_text(
        message,
        parse_mode="HTML",
        reply_markup=keyboard,
    )


async def career_stats_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    group_id = get_group_id(update)
    if group_id is None:
        await query.edit_message_text("Use this leaderboard inside your group.")
        return

    view = query.data.split(":", 1)[1]
    if view not in CAREER_VIEWS:
        await query.edit_message_text("Unknown leaderboard view.")
        return

    message, keyboard = career_stats_message(
        group_id, view,
        update.effective_user.id if update.effective_user else None,
    )
    try:
        await query.edit_message_text(
            message,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
    except BadRequest as exc:
        if "Message is not modified" in str(exc):
            logger.debug("Career leaderboard is already up to date.")
        else:
            raise


def create_excel_report(group_id, code):
    from openpyxl import Workbook
    from openpyxl.worksheet.table import Table, TableStyleInfo
    from openpyxl.styles import Font, Alignment
    from openpyxl.utils import get_column_letter

    tournament, fixtures = get_fixtures(group_id, code)
    if not tournament:
        raise ValueError("Tournament not found.")

    leaderboard = get_leaderboard(group_id, code)

    wb = Workbook()
    ws = wb.active
    ws.title = "Fixtures"

    is_singles = tournament["format"] == "singles"

    if is_singles:
        ws.append([
            "Match", "Court", "Player A", "Player B",
            "Score A", "Score B", "Status", "Played At",
        ])
        for m in fixtures:
            ws.append([
                m["match_number"], m["court_number"],
                m["team_a1"], m["team_b1"],
                m["score_a"], m["score_b"],
                m["status"], m["played_at"],
            ])
    else:
        ws.append([
            "Match", "Court", "Team A Player 1", "Team A Player 2",
            "Team B Player 1", "Team B Player 2", "Score A",
            "Score B", "Status", "Played At",
        ])
        for m in fixtures:
            ws.append([
                m["match_number"], m["court_number"],
                m["team_a1"], m["team_a2"],
                m["team_b1"], m["team_b2"],
                m["score_a"], m["score_b"],
                m["status"], m["played_at"],
            ])

    results = wb.create_sheet("Results")
    results.append([
        "Match", "Court", "Team A", "Team B",
        "Score A", "Score B", "Winner",
    ])

    for m in fixtures:
        if m["status"] != "completed":
            continue
        if tournament["format"] == "singles":
            side_a, side_b = m["team_a1"], m["team_b1"]
        else:
            side_a = f'{m["team_a1"]} & {m["team_a2"]}'
            side_b = f'{m["team_b1"]} & {m["team_b2"]}'
        winner = side_a if m["score_a"] > m["score_b"] else side_b
        results.append([
            m["match_number"], m["court_number"],
            side_a, side_b, m["score_a"], m["score_b"], winner,
        ])

    board = wb.create_sheet("Leaderboard")
    board.append([
        "Rank", "Player", "Matches Played", "Wins", "Losses",
        "Points For", "Points Against", "Goal Difference", "Win %",
    ])

    for p in leaderboard:
        board.append([
            p["rank"], p["player"], p["mp"], p["w"], p["l"],
            p["pf"], p["pa"], p["gd"], p["win_pct"],
        ])

    for sheet in wb.worksheets:
        sheet.freeze_panes = "A2"
        sheet.row_dimensions[1].font = Font(bold=True, color="FFFFFF")
        sheet.row_dimensions[1].alignment = Alignment(horizontal="center")
        for cell in sheet[1]:
            cell.fill = __import__("openpyxl").styles.PatternFill(
                "solid", fgColor="245B78"
            )

        for column in sheet.columns:
            width = max(
                len(str(cell.value or "")) for cell in column
            )
            letter = get_column_letter(column[0].column)
            sheet.column_dimensions[letter].width = min(width + 3, 32)

        if sheet.max_row >= 2:
            table = Table(
                displayName="Table" + sheet.title.replace(" ", ""),
                ref=f"A1:{get_column_letter(sheet.max_column)}{sheet.max_row}",
            )
            table.tableStyleInfo = TableStyleInfo(
                name="TableStyleMedium2",
                showRowStripes=True,
                showColumnStripes=False,
            )
            sheet.add_table(table)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


async def export_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    group_id = get_group_id(update)
    if group_id is None:
        await update.effective_message.reply_text("Use this command in your group.")
        return

    if len(context.args) != 1:
        await update.effective_message.reply_text(
            "Usage: /export TOURNAMENT_CODE"
        )
        return

    code = context.args[0].upper()

    try:
        buffer = create_excel_report(group_id, code)
        await update.effective_message.reply_document(
            document=buffer,
            filename=f"{code}-tournament-report.xlsx",
            caption=f"🏓 Tournament report: {code}",
        )
    except ValueError as exc:
        await update.effective_message.reply_text(f"❌ {exc}")
    except Exception:
        logger.exception("Excel export failed")
        await update.effective_message.reply_text("Unable to create Excel report.")


def get_report_handlers():
    return [
        CommandHandler("summary", summary_command),
        CommandHandler("history", history_command),
        CommandHandler("stats", stats_command),
        CallbackQueryHandler(career_stats_callback, pattern=r"^career:"),
        CommandHandler("playerstats", playerstats_command),
        CommandHandler("export", export_command),
    ]
