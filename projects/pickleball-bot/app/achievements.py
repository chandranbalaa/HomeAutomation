"""Tournament achievement calculation and persistent award tracking."""

import html
import json
import logging

from database import connect, get_leaderboard

logger = logging.getLogger("pickleball_bot.achievements")

MIN_STREAK = 5
RECORD_TYPES = ("winning_streak_record", "partnership_streak_record")


def _award(rows, key, player_id, title, description,
           achievement_type, tournament_id=None, match_id=None,
           partner_id=None, details=None):
    rows.append({
        "award_key": key,
        "player_id": player_id,
        "partner_id": partner_id,
        "achievement_type": achievement_type,
        "title": title,
        "description": description,
        "tournament_id": tournament_id,
        "match_id": match_id,
        "details_json": json.dumps(details or {}, sort_keys=True),
    })


def _record_breaks(events, target_tournament_id=None):
    """Return tournament-by-tournament all-time streak record improvements."""
    if not events:
        return []

    events = sorted(
        events,
        key=lambda e: (e["event_time"], e["event_order"], e["match_id"]),
    )

    awards = []
    previous_best = 0
    current_tournament = None
    current_best = 0
    current_best_event = None
    run = 0

    def finish_tournament():
        nonlocal previous_best
        if (
            current_tournament is not None
            and current_best >= MIN_STREAK
            and current_best > previous_best
            and current_best_event is not None
            and (
                target_tournament_id is None
                or current_tournament == target_tournament_id
            )
        ):
            awards.append((current_best, current_best_event))
        previous_best = max(previous_best, current_best)

    for event in events:
        tid = event["tournament_id"]

        if tid != current_tournament:
            if current_tournament is not None:
                finish_tournament()

            current_tournament = tid
            # A winning streak can carry across tournament boundaries.
            current_best = run
            current_best_event = event if run else None

        if event["won"]:
            run += 1
            if run > current_best:
                current_best = run
                current_best_event = event
        else:
            run = 0

    finish_tournament()
    return awards


def _career_milestone_awards(group_id, tournament_id=None):
    """Calculate career PF/GD milestones for baseline or one tournament."""
    from reports import get_career_stats

    def player_map(rows):
        return {int(row["player_id"]): row for row in rows}

    if tournament_id is None:
        previous = {}
        current = player_map(
            get_career_stats(group_id, include_inactive=True)
        )
    else:
        previous = player_map(get_career_stats(
            group_id,
            include_inactive=True,
            before_tournament_id=tournament_id,
        ))
        current = player_map(get_career_stats(
            group_id,
            include_inactive=True,
            through_tournament_id=tournament_id,
        ))

    awards = []

    for pid, stats in current.items():
        name = stats["player"]
        pf = int(stats["pf"])
        gd = int(stats["gd"])

        old = previous.get(pid, {})
        old_pf = int(old.get("pf", 0))
        old_gd = int(old.get("gd", 0))

        if tournament_id is None:
            point_thresholds = range(500, (pf // 500) * 500 + 1, 500)
            gd_thresholds = range(
                50, (max(gd, 0) // 50) * 50 + 1, 50
            )
        else:
            point_thresholds = range(
                (old_pf // 500 + 1) * 500,
                (pf // 500 + 1) * 500,
                500,
            )
            gd_thresholds = (
                range(
                    (max(old_gd, 0) // 50 + 1) * 50,
                    (gd // 50 + 1) * 50,
                    50,
                )
                if gd > old_gd and gd > 0 else ()
            )

        for threshold in point_thresholds:
            _award(
                awards,
                f"career_points:{pid}:{threshold}",
                pid,
                "Career Points Milestone",
                f"Reached {threshold} career points",
                "career_points_milestone",
                tournament_id=tournament_id,
                details={
                    "player_name": name,
                    "milestone": threshold,
                    "total": pf,
                },
            )

        for threshold in gd_thresholds:
            _award(
                awards,
                f"career_gd:{pid}:{threshold}",
                pid,
                "Career Point Difference Milestone",
                f"Reached +{threshold} career point difference",
                "career_gd_milestone",
                tournament_id=tournament_id,
                details={
                    "player_name": name,
                    "milestone": threshold,
                    "total": gd,
                },
            )

    return awards


def calculate_awards(group_id, tournament_id=None):
    """Calculate new individual and partnership streak records.

    With no tournament_id, return all historical record improvements.
    With a tournament_id, return only records improved in that tournament.
    """
    with connect() as db:
        players = {
            r["player_id"]: r["display_name"]
            for r in db.execute(
                "SELECT player_id, display_name FROM players WHERE group_id=?",
                (group_id,),
            )
        }

        matches = [dict(r) for r in db.execute("""
            SELECT m.match_id, m.tournament_id, m.match_number,
                   m.player_a1, m.player_a2, m.player_b1, m.player_b2,
                   m.score_a, m.score_b, m.played_at,
                   t.format, t.created_at, t.completed_at
            FROM matches m
            JOIN tournaments t ON t.tournament_id=m.tournament_id
            WHERE t.group_id=?
              AND m.status='completed'
              AND m.score_a IS NOT NULL
              AND m.score_b IS NOT NULL
        """, (group_id,))]

        audits = {}
        for row in db.execute("""
            SELECT match_id, audit_id, action, created_at
            FROM score_audit
            WHERE action IN ('submitted', 'imported', 'corrected')
            ORDER BY audit_id
        """):
            audits.setdefault(row["match_id"], []).append(dict(row))

    individual = {pid: [] for pid in players}
    pairs = {}

    for match in matches:
        history = audits.get(match["match_id"], [])

        # Prefer the original submission/import. If absent, use the
        # earliest correction. Otherwise fall back to played_at.
        original = next(
            (a for a in history if a["action"] in ("submitted", "imported")),
            None,
        )
        audit = original or next(
            (a for a in history if a["action"] == "corrected"),
            None,
        )

        if audit:
            event_time = audit["created_at"]
            event_order = audit["audit_id"]
        else:
            event_time = (
                match["played_at"]
                or match["completed_at"]
                or match["created_at"]
                or ""
            )
            event_order = 1_000_000_000_000 + match["match_id"]

        score_a = match["score_a"]
        score_b = match["score_b"]

        for pid in (match["player_a1"], match["player_a2"],
                    match["player_b1"], match["player_b2"]):
            if pid is None or pid not in players:
                continue

            side_a = pid in (match["player_a1"], match["player_a2"])
            individual[pid].append({
                "tournament_id": match["tournament_id"],
                "match_id": match["match_id"],
                "event_time": event_time,
                "event_order": event_order,
                "won": score_a > score_b if side_a else score_b > score_a,
            })

        if match["format"] != "singles":
            for p1, p2, won in (
                (match["player_a1"], match["player_a2"], score_a > score_b),
                (match["player_b1"], match["player_b2"], score_b > score_a),
            ):
                if (
                    p1 is None or p2 is None or p1 == p2
                    or p1 not in players or p2 not in players
                ):
                    continue

                pair = tuple(sorted((p1, p2)))
                pairs.setdefault(pair, []).append({
                    "tournament_id": match["tournament_id"],
                    "match_id": match["match_id"],
                    "event_time": event_time,
                    "event_order": event_order,
                    "won": won,
                })

    awards = []

    for pid, history in individual.items():
        for streak, event in _record_breaks(history, tournament_id):
            name = players[pid]
            _award(
                awards,
                f"record:winning_streak:{pid}:{event['match_id']}",
                pid,
                "New Career Winning Streak!",
                f"{streak} consecutive match victories",
                "winning_streak_record",
                tournament_id=event["tournament_id"],
                match_id=event["match_id"],
                details={
                    "streak": streak,
                    "player_name": name,
                },
            )

    for pair, history in pairs.items():
        p1, p2 = pair
        pair_name = f"{players[p1]} & {players[p2]}"

        for streak, event in _record_breaks(history, tournament_id):
            _award(
                awards,
                f"record:partnership_streak:{p1}:{p2}:{event['match_id']}",
                p1,
                "New Partnership Record!",
                f"{streak} consecutive partnership victories",
                "partnership_streak_record",
                tournament_id=event["tournament_id"],
                match_id=event["match_id"],
                partner_id=p2,
                details={
                    "streak": streak,
                    "pair_name": pair_name,
                    "pair_key": f"{p1}:{p2}",
                },
            )

    # First-ever podium achievements. Use the official leaderboard and
    # player IDs; only emit an award when the target tournament is the
    # player's first finish at that particular podium position.
    if tournament_id is not None:
        with connect() as db:
            tournament_history = db.execute("""
                SELECT tournament_id, tournament_code, format
                FROM tournaments
                WHERE group_id = ?
                  AND status = 'completed'
                  AND tournament_id <= ?
                ORDER BY tournament_id
            """, (group_id, tournament_id)).fetchall()

        seen_podiums = set()
        for tournament in tournament_history:
            tid = tournament["tournament_id"]
            try:
                standings = get_leaderboard(
                    group_id, tournament["tournament_code"]
                )
            except Exception:
                logger.exception(
                    "Could not calculate podium achievements for %s",
                    tournament["tournament_code"],
                )
                continue

            with connect() as db:
                participants = {
                    row["player_id"]: row["display_name"]
                    for row in db.execute("""
                        SELECT p.player_id, p.display_name
                        FROM tournament_players tp
                        JOIN players p ON p.player_id = tp.player_id
                        WHERE tp.tournament_id = ?
                    """, (tid,))
                }

            name_to_id = {
                name: pid for pid, name in participants.items()
            }

            for standing in standings:
                rank = standing.get("rank")
                if rank not in (1, 2, 3):
                    continue

                if tournament["format"] == "fixed_doubles":
                    identities = standing.get("members", ())
                else:
                    pid = name_to_id.get(standing.get("player"))
                    identities = (pid,) if pid is not None else ()

                for pid in identities:
                    if pid not in participants:
                        continue
                    key = (pid, rank)
                    if key in seen_podiums:
                        continue
                    seen_podiums.add(key)

                    if tid != tournament_id:
                        continue

                    medal = {1: "🥇", 2: "🥈", 3: "🥉"}[rank]
                    heading = {
                        1: "FIRST CHAMPION",
                        2: "FIRST RUNNER-UP",
                        3: "FIRST THIRD-PLACE FINISH",
                    }[rank]
                    place = {1: "1st", 2: "2nd", 3: "3rd"}[rank]
                    name = participants[pid]
                    _award(
                        awards,
                        f"first_podium:{pid}:{rank}",
                        pid,
                        heading,
                        f"First-ever {place} place finish!",
                        "first_podium",
                        tournament_id=tid,
                        details={
                            "rank": rank,
                            "player_name": name,
                        },
                    )

    awards.extend(_career_milestone_awards(group_id, tournament_id))

    return awards


def initialize_baseline(group_id):
    """Silently register existing records as historical achievements."""
    candidates = calculate_awards(group_id)

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        exists = db.execute(
            "SELECT 1 FROM achievement_baselines WHERE group_id=?",
            (group_id,),
        ).fetchone()

        if exists:
            return False

        for a in candidates:
            db.execute("""
                INSERT OR IGNORE INTO achievement_awards (
                    group_id, award_key, player_id, partner_id,
                    achievement_type, title, description,
                    tournament_id, match_id, details_json, notified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """, (
                group_id, a["award_key"], a["player_id"], a["partner_id"],
                a["achievement_type"], a["title"], a["description"],
                a["tournament_id"], a["match_id"], a["details_json"],
            ))

        db.execute(
            "INSERT INTO achievement_baselines (group_id) VALUES (?)",
            (group_id,),
        )

    logger.info(
        "Achievement baseline initialized for group %s (%s records)",
        group_id, len(candidates),
    )
    return True


def collect_new_achievements(group_id, tournament_id):
    """Persist and return only new records from the completed tournament."""
    candidates = calculate_awards(group_id, tournament_id)

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        baseline = db.execute(
            "SELECT 1 FROM achievement_baselines WHERE group_id=?",
            (group_id,),
        ).fetchone()

        if not baseline:
            raise RuntimeError(
                "Achievement baseline missing. Initialize it before "
                "processing tournament achievements."
            )

        for a in candidates:
            db.execute("""
                INSERT OR IGNORE INTO achievement_awards (
                    group_id, award_key, player_id, partner_id,
                    achievement_type, title, description,
                    tournament_id, match_id, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                group_id, a["award_key"], a["player_id"], a["partner_id"],
                a["achievement_type"], a["title"], a["description"],
                a["tournament_id"], a["match_id"], a["details_json"],
            ))

        pending = db.execute("""
            SELECT award_key, player_id, partner_id,
                   achievement_type, title, description,
                   tournament_id, match_id, details_json
            FROM achievement_awards
            WHERE group_id=?
              AND tournament_id=?
              AND notified_at IS NULL
              AND achievement_type IN (
                  'winning_streak_record', 'partnership_streak_record',
                  'first_podium', 'career_points_milestone',
                  'career_gd_milestone'
              )
            ORDER BY award_id
        """, (group_id, tournament_id)).fetchall()

        return [dict(row) for row in pending]


def mark_achievements_notified(group_id, awards):
    """Mark only successfully sent awards as notified."""
    keys = [a["award_key"] for a in awards]
    if not keys:
        return

    with connect() as db:
        db.executemany("""
            UPDATE achievement_awards
            SET notified_at=CURRENT_TIMESTAMP
            WHERE group_id=? AND award_key=? AND notified_at IS NULL
        """, [(group_id, key) for key in keys])


def format_achievement_message(awards):
    """Format one concise entry for each new record."""
    if not awards:
        return None, []

    lines = ["🏆 <b>NEW ACHIEVEMENTS</b>"]
    included = []

    for award in awards:
        details = json.loads(award["details_json"] or "{}")
        streak = int(details.get("streak", 0))

        if award["achievement_type"] == "first_podium":
            rank = int(details.get("rank", 0))
            if rank not in (1, 2, 3):
                continue
            icon = {1: "🥇", 2: "🥈", 3: "🥉"}[rank]
            name = html.escape(
                details.get("player_name", "Player").upper()
            )
            heading = {
                1: "FIRST CHAMPION",
                2: "FIRST RUNNER-UP",
                3: "FIRST THIRD-PLACE FINISH",
            }[rank]
            place = {1: "1st", 2: "2nd", 3: "3rd"}[rank]
            lines.extend([
                "",
                icon,
                f"<b>{name}</b>",
                f"<b>{heading}</b>",
                f"First-ever {place} place finish!",
            ])
            included.append(award)
            continue

        if award["achievement_type"] in (
            "career_points_milestone", "career_gd_milestone"
        ):
            name = html.escape(
                details.get("player_name", "Player").upper()
            )
            milestone = int(details.get("milestone", 0))
            total = int(details.get("total", 0))

            if award["achievement_type"] == "career_points_milestone":
                icon = "🎯"
                heading = "CAREER POINTS MILESTONE"
                description = (
                    f"Reached {milestone:,} career points (PF) "
                    f"· Current PF: {total:,}"
                )
            else:
                icon = "📈"
                heading = "CAREER POINT DIFFERENCE MILESTONE"
                description = (
                    f"Reached +{milestone:,} career point difference (GD) "
                    f"· Current GD: {total:+,}"
                )

            lines.extend([
                "",
                icon,
                f"<b>{name}</b>",
                f"<b>{heading}</b>",
                description,
            ])
            included.append(award)
            continue

        if award["achievement_type"] == "winning_streak_record":
            icon = "🔥"
            name = html.escape(details.get("player_name", "Player").upper())
            heading = "New Career Winning Streak!"
            description = f"{streak} consecutive match victories"
        elif award["achievement_type"] == "partnership_streak_record":
            icon = "🤝"
            name = html.escape(details.get("pair_name", "Partnership").upper())
            heading = "New Partnership Record!"
            description = f"{streak} consecutive partnership victories"
        else:
            continue

        lines.extend([
            "",
            icon,
            f"<b>{name}</b>",
            f"<b>{streak} MATCHES</b>",
            heading,
            description,
        ])
        included.append(award)

    if not included:
        return None, []

    return "\n".join(lines), included
