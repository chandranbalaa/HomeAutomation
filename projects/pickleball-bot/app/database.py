import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = Path(os.getenv(
    "DATABASE_PATH",
    str(BASE_DIR / "data" / "tournament.db")
))

DB_PATH.parent.mkdir(parents=True, exist_ok=True)


@contextmanager
def connect():
    db = sqlite3.connect(DB_PATH, timeout=30)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            yield db
    finally:
        db.close()



def _validate_tournament_fixtures(player_ids, fixtures, court_count, tournament_format):
    """Reject invalid fixture schedules before they are persisted."""
    players = set(player_ids)

    if not 1 <= court_count <= 4:
        raise ValueError("Invalid fixture schedule: court count must be 1–4.")

    if not fixtures:
        raise ValueError("Invalid fixture schedule: no matches were generated.")

    if tournament_format not in ("singles", "fixed_doubles", "americano_doubles"):
        raise ValueError("Invalid fixture schedule: unknown tournament format.")

    appearances = set()
    rounds = {}

    for expected_number, match in enumerate(fixtures, start=1):
        try:
            match_number = int(match["match_number"])
            round_number = int(match["round_number"])
            court_number = int(match["court_number"])
            a1 = int(match["player_a1"])
            a2 = int(match["player_a2"])
            b1 = int(match["player_b1"])
            b2 = int(match["player_b2"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid fixture schedule: match {expected_number} "
                "has missing or invalid fields."
            ) from exc

        if match_number != expected_number:
            raise ValueError(
                "Invalid fixture schedule: match numbers are not sequential."
            )

        if round_number < 1 or court_number < 1:
            raise ValueError(
                f"Invalid fixture schedule: match {match_number} "
                "has an invalid round or court number."
            )

        if tournament_format == "singles":
            if a1 != a2 or b1 != b2 or a1 == b1:
                raise ValueError(
                    f"Invalid fixture schedule: Singles match {match_number} "
                    "must contain two different players, one per side."
                )
            participants = {a1, b1}
        else:
            participant_list = [a1, a2, b1, b2]
            if len(set(participant_list)) != 4:
                raise ValueError(
                    f"Invalid fixture schedule: match {match_number} "
                    "must contain four distinct players."
                )
            participants = set(participant_list)

        if not participants.issubset(players):
            raise ValueError(
                f"Invalid fixture schedule: match {match_number} "
                "contains a player outside the selected tournament."
            )

        appearances.update(participants)
        rounds.setdefault(round_number, []).append(
            (court_number, participants, match_number)
        )

    if appearances != players:
        missing = sorted(players - appearances)
        raise ValueError(
            "Invalid fixture schedule: selected players are missing "
            f"from the fixtures: {missing}"
        )

    round_numbers = sorted(rounds)
    if round_numbers != list(range(1, len(round_numbers) + 1)):
        raise ValueError(
            "Invalid fixture schedule: round numbers must be consecutive "
            "starting at 1."
        )

    for round_number, matches in rounds.items():
        if len(matches) > court_count:
            raise ValueError(
                f"Invalid fixture schedule: round {round_number} has "
                f"{len(matches)} matches but only {court_count} courts."
            )

        court_numbers = sorted(item[0] for item in matches)
        if court_numbers != list(range(1, len(matches) + 1)):
            raise ValueError(
                f"Invalid fixture schedule: court assignments in round "
                f"{round_number} must be consecutive starting at Court 1."
            )

        seen_players = set()
        for _, participants, match_number in matches:
            overlap = seen_players & participants
            if overlap:
                raise ValueError(
                    f"Invalid fixture schedule: player(s) "
                    f"{sorted(overlap)} appear more than once in round "
                    f"{round_number} (match {match_number})."
                )
            seen_players.update(participants)

    return True


def initialize():
    with connect() as db:
        db.execute("PRAGMA journal_mode = WAL")

        db.executescript("""
        CREATE TABLE IF NOT EXISTS groups (
            group_id INTEGER PRIMARY KEY,
            group_title TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS players (
            player_id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            display_name TEXT NOT NULL,
            telegram_user_id INTEGER,
            telegram_username TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (group_id) REFERENCES groups(group_id),
            UNIQUE (group_id, display_name COLLATE NOCASE),
            UNIQUE (group_id, telegram_user_id)
        );

        CREATE TABLE IF NOT EXISTS tournaments (
            tournament_id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            tournament_code TEXT NOT NULL,
            tournament_name TEXT NOT NULL,
            format TEXT NOT NULL DEFAULT 'americano_doubles',
            points_target INTEGER NOT NULL DEFAULT 15,
            court_count INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'setup',
            is_simulation INTEGER NOT NULL DEFAULT 0,
            created_by INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT,
            FOREIGN KEY (group_id) REFERENCES groups(group_id),
            UNIQUE (group_id, tournament_code)
        );

        CREATE TABLE IF NOT EXISTS tournament_players (
            tournament_id INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            PRIMARY KEY (tournament_id, player_id),
            FOREIGN KEY (tournament_id) REFERENCES tournaments(tournament_id),
            FOREIGN KEY (player_id) REFERENCES players(player_id)
        );

        CREATE TABLE IF NOT EXISTS matches (
            match_id INTEGER PRIMARY KEY AUTOINCREMENT,
            tournament_id INTEGER NOT NULL,
            match_number INTEGER NOT NULL,
            court_number INTEGER,
            player_a1 INTEGER NOT NULL,
            player_a2 INTEGER NOT NULL,
            player_b1 INTEGER NOT NULL,
            player_b2 INTEGER NOT NULL,
            score_a INTEGER,
            score_b INTEGER,
            status TEXT NOT NULL DEFAULT 'scheduled',
            played_at TEXT,
            UNIQUE (tournament_id, match_number),
            FOREIGN KEY (tournament_id) REFERENCES tournaments(tournament_id),
            FOREIGN KEY (player_a1) REFERENCES players(player_id),
            FOREIGN KEY (player_a2) REFERENCES players(player_id),
            FOREIGN KEY (player_b1) REFERENCES players(player_id),
            FOREIGN KEY (player_b2) REFERENCES players(player_id)
        );

        CREATE TABLE IF NOT EXISTS score_audit (
            audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id INTEGER NOT NULL,
            submitted_by INTEGER,
            old_score_a INTEGER,
            old_score_b INTEGER,
            new_score_a INTEGER NOT NULL,
            new_score_b INTEGER NOT NULL,
            action TEXT NOT NULL DEFAULT 'submitted',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (match_id) REFERENCES matches(match_id)
        );

        CREATE TABLE IF NOT EXISTS match_announcements (
            chat_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            match_id INTEGER NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (chat_id, message_id),
            FOREIGN KEY (match_id) REFERENCES matches(match_id)
        );

        CREATE INDEX IF NOT EXISTS idx_players_group
            ON players(group_id);

        CREATE INDEX IF NOT EXISTS idx_tournaments_group
            ON tournaments(group_id);

        CREATE INDEX IF NOT EXISTS idx_matches_tournament
            ON matches(tournament_id);
        """)

        # Forfeit records are kept separately from score_audit because
        # forfeits have no numeric score.
        db.executescript("""
        CREATE TABLE IF NOT EXISTS match_forfeits (
            match_id INTEGER PRIMARY KEY,
            forfeiting_side TEXT NOT NULL
                CHECK (forfeiting_side IN ('A', 'B')),
            reason TEXT,
            submitted_by INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (match_id) REFERENCES matches(match_id)
        );

        CREATE TABLE IF NOT EXISTS match_forfeit_audit (
            audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id INTEGER NOT NULL,
            action TEXT NOT NULL
                CHECK (action IN ('recorded', 'reversed')),
            forfeiting_side TEXT,
            reason TEXT,
            submitted_by INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (match_id) REFERENCES matches(match_id)
        );

        CREATE INDEX IF NOT EXISTS idx_forfeit_audit_match
            ON match_forfeit_audit(match_id);
        """)

        db.executescript("""
        CREATE TABLE IF NOT EXISTS match_abandonments (
            match_id INTEGER PRIMARY KEY,
            reason TEXT NOT NULL,
            submitted_by INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (match_id) REFERENCES matches(match_id)
        );
        """)

        # Persistent achievement records. These tables do not alter
        # tournament scoring, fixtures, or existing player statistics.
        db.executescript("""
        CREATE TABLE IF NOT EXISTS achievement_awards (
            award_id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            award_key TEXT NOT NULL,
            player_id INTEGER,
            partner_id INTEGER,
            achievement_type TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            tournament_id INTEGER,
            match_id INTEGER,
            details_json TEXT NOT NULL DEFAULT '{}',
            earned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            notified_at TEXT,
            UNIQUE (group_id, award_key)
        );

        CREATE INDEX IF NOT EXISTS idx_achievement_awards_group
            ON achievement_awards(group_id);

        CREATE INDEX IF NOT EXISTS idx_achievement_awards_player
            ON achievement_awards(group_id, player_id);

        CREATE TABLE IF NOT EXISTS achievement_baselines (
            group_id INTEGER PRIMARY KEY,
            initialized_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """)

        # Provisional live scoring, kept separate from completed match results.
        db.executescript("""
        CREATE TABLE IF NOT EXISTS match_live_scores (
            match_id INTEGER PRIMARY KEY,
            score_a INTEGER NOT NULL DEFAULT 0 CHECK (score_a >= 0),
            score_b INTEGER NOT NULL DEFAULT 0 CHECK (score_b >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'finalized', 'cancelled')),
            revision INTEGER NOT NULL DEFAULT 0,
            message_chat_id INTEGER,
            message_id INTEGER,
            started_by INTEGER NOT NULL,
            updated_by INTEGER NOT NULL,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            finalized_at TEXT,
            FOREIGN KEY (match_id) REFERENCES matches(match_id)
                ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS match_live_score_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id INTEGER NOT NULL,
            revision INTEGER NOT NULL,
            action TEXT NOT NULL
                CHECK (action IN (
                    'started', 'increment', 'decrement', 'undo', 'finalized'
                )),
            side TEXT CHECK (side IN ('A', 'B') OR side IS NULL),
            delta INTEGER NOT NULL DEFAULT 0,
            old_score_a INTEGER NOT NULL,
            old_score_b INTEGER NOT NULL,
            new_score_a INTEGER NOT NULL,
            new_score_b INTEGER NOT NULL,
            actor_telegram_id INTEGER NOT NULL,
            undo_of_event_id INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (match_id) REFERENCES matches(match_id)
                ON DELETE CASCADE,
            FOREIGN KEY (undo_of_event_id)
                REFERENCES match_live_score_events(event_id)
        );

        CREATE INDEX IF NOT EXISTS idx_live_score_events_match
            ON match_live_score_events(match_id, event_id);
        """)

        # Non-destructive schema migrations.
        migrations = {
            "players": {
                "is_active": "INTEGER NOT NULL DEFAULT 1",
            },
            "tournaments": {
                "scoring_type": "TEXT NOT NULL DEFAULT 'legacy'",
                "revenge_round": "INTEGER NOT NULL DEFAULT 0",
                "rest_fairness": "INTEGER NOT NULL DEFAULT 0",
                "americano_schedule": "TEXT NOT NULL DEFAULT 'all_combinations'",
                "is_simulation": "INTEGER NOT NULL DEFAULT 0",
            },
            "matches": {
                "round_number": "INTEGER NOT NULL DEFAULT 1",
            },
        }

        for table, columns in migrations.items():
            existing = {
                row["name"]
                for row in db.execute(f"PRAGMA table_info({table})")
            }

            for column, definition in columns.items():
                if column not in existing:
                    db.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                    )


def register_group(group_id, title):
    with connect() as db:
        db.execute("""
            INSERT INTO groups (group_id, group_title)
            VALUES (?, ?)
            ON CONFLICT(group_id) DO UPDATE SET
                group_title = excluded.group_title
        """, (group_id, title))


def add_player(group_id, name, telegram_user_id=None, username=None):
    name = " ".join(name.strip().split())
    if not name:
        raise ValueError("Player name cannot be empty.")

    with connect() as db:
        if telegram_user_id is not None:
            existing = db.execute("""
                SELECT * FROM players
                WHERE group_id = ? AND telegram_user_id = ?
            """, (group_id, telegram_user_id)).fetchone()

            if existing:
                if not existing["is_active"]:
                    db.execute("""
                        UPDATE players
                        SET is_active = 1,
                            telegram_username = COALESCE(?, telegram_username)
                        WHERE player_id = ?
                    """, (username, existing["player_id"]))
                    existing = db.execute("""
                        SELECT * FROM players WHERE player_id = ?
                    """, (existing["player_id"],)).fetchone()
                    return dict(existing), True

                return dict(existing), False

        existing_name = db.execute("""
            SELECT * FROM players
            WHERE group_id = ? AND display_name = ? COLLATE NOCASE
        """, (group_id, name)).fetchone()

        if existing_name:
            if not existing_name["is_active"]:
                db.execute("""
                    UPDATE players
                    SET is_active = 1,
                        telegram_user_id = COALESCE(telegram_user_id, ?),
                        telegram_username = COALESCE(?, telegram_username)
                    WHERE player_id = ?
                """, (telegram_user_id, username, existing_name["player_id"]))

                updated = db.execute("""
                    SELECT * FROM players WHERE player_id = ?
                """, (existing_name["player_id"],)).fetchone()
                return dict(updated), True

            if telegram_user_id is not None and not existing_name["telegram_user_id"]:
                db.execute("""
                    UPDATE players
                    SET telegram_user_id = ?, telegram_username = ?
                    WHERE player_id = ?
                """, (telegram_user_id, username, existing_name["player_id"]))

                updated = db.execute("""
                    SELECT * FROM players WHERE player_id = ?
                """, (existing_name["player_id"],)).fetchone()
                return dict(updated), False

            return dict(existing_name), False

        cursor = db.execute("""
            INSERT INTO players (
                group_id, display_name, telegram_user_id, telegram_username
            )
            VALUES (?, ?, ?, ?)
        """, (group_id, name, telegram_user_id, username))

        player = db.execute("""
            SELECT * FROM players WHERE player_id = ?
        """, (cursor.lastrowid,)).fetchone()

        return dict(player), True


def remove_player(group_id, name):
    name = " ".join(name.strip().split())
    if not name:
        raise ValueError("Player name cannot be empty.")

    with connect() as db:
        player = db.execute("""
            SELECT * FROM players
            WHERE group_id = ?
              AND display_name = ? COLLATE NOCASE
              AND is_active = 1
        """, (group_id, name)).fetchone()

        if not player:
            raise ValueError(f"No active player found with the name '{name}'.")

        active_tournament = db.execute("""
            SELECT t.tournament_code, t.tournament_name
            FROM tournament_players tp
            JOIN tournaments t ON t.tournament_id = tp.tournament_id
            WHERE tp.player_id = ? AND t.status = 'active'
            LIMIT 1
        """, (player["player_id"],)).fetchone()

        if active_tournament:
            raise ValueError(
                f"Cannot remove {player['display_name']}: they are in active "
                f"tournament {active_tournament['tournament_code']} "
                f"({active_tournament['tournament_name']})."
            )

        db.execute("""
            UPDATE players SET is_active = 0
            WHERE player_id = ? AND group_id = ?
        """, (player["player_id"], group_id))

        return dict(player)


def list_players(group_id):
    with connect() as db:
        rows = db.execute("""
            SELECT player_id, display_name, telegram_user_id
            FROM players
            WHERE group_id = ? AND is_active = 1
            ORDER BY display_name COLLATE NOCASE
        """, (group_id,)).fetchall()

    return [dict(row) for row in rows]


def get_database_summary():
    with connect() as db:
        groups = db.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
        players = db.execute("SELECT COUNT(*) FROM players").fetchone()[0]
        tournaments = db.execute("SELECT COUNT(*) FROM tournaments").fetchone()[0]
        matches = db.execute("SELECT COUNT(*) FROM matches").fetchone()[0]

    return {
        "groups": groups,
        "players": players,
        "tournaments": tournaments,
        "matches": matches,
        "path": str(DB_PATH),
    }


def create_tournament(
    group_id,
    player_ids,
    court_count=1,
    points_target=15,
    created_by=None,
    tournament_format="americano_doubles",
    scoring_type="legacy",
    revenge_round=False,
    rest_fairness=True,
    americano_schedule="all_combinations",
):
    import secrets
    from datetime import datetime
    from scheduler import (
        generate_fixtures,
        generate_singles_fixtures,
        generate_fixed_doubles_fixtures,
    )

    player_ids = list(dict.fromkeys(int(p) for p in player_ids))

    if court_count < 1 or court_count > 4:
        raise ValueError("Court count must be between 1 and 4.")

    if tournament_format == "singles":
        if len(player_ids) < 2:
            raise ValueError("Singles requires at least two players.")
        if scoring_type not in ("service_point", "rally_point"):
            raise ValueError("Select Service Point or Rally Point.")
        points_target = 15
        fixtures = generate_singles_fixtures(
            player_ids, court_count, revenge_round, rest_fairness
        )
        tournament_name = "Singles " + scoring_type.replace("_", " ").title()

    elif tournament_format == "fixed_doubles":
        if len(player_ids) < 4 or len(player_ids) % 2:
            raise ValueError(
                "Fixed Doubles requires an even number of at least four players."
            )
        if scoring_type not in ("service_point", "rally_point"):
            raise ValueError("Select Service Point or Rally Point.")
        points_target = 15
        fixtures = generate_fixed_doubles_fixtures(
            player_ids, court_count, revenge_round, rest_fairness
        )
        tournament_name = "Fixed Doubles " + scoring_type.replace("_", " ").title()

    elif tournament_format == "americano_doubles":
        if len(player_ids) < 4:
            raise ValueError("Americano requires at least four players.")
        if len(player_ids) > 16:
            raise ValueError("Americano supports a maximum of 16 players.")
        if points_target not in (11, 15, 21):
            raise ValueError("Scoring target must be 11, 15 or 21.")
        if scoring_type != "legacy":
            raise ValueError("Americano must use its existing scoring rules.")
        if americano_schedule not in ("standard", "all_combinations"):
            raise ValueError("Invalid Americano schedule mode.")

        fixtures = generate_fixtures(
            player_ids, court_count, americano_schedule
        )

        if revenge_round:
            original_fixtures = list(fixtures)
            original_round_count = max(
                int(f["round_number"]) for f in original_fixtures
            )

            revenge_fixtures = []
            for index, original in enumerate(original_fixtures, start=1):
                revenge = dict(original)
                revenge["match_number"] = (
                    len(original_fixtures) + index
                )
                revenge["round_number"] = (
                    int(original["round_number"]) + original_round_count
                )
                revenge_fixtures.append(revenge)

            fixtures = original_fixtures + revenge_fixtures

        tournament_name = "Americano"

    else:
        raise ValueError("Unknown tournament format.")


    _validate_tournament_fixtures(
        player_ids, fixtures, court_count, tournament_format
    )


    with connect() as db:
        placeholders = ",".join("?" for _ in player_ids)

        registered = db.execute(
            f"""
            SELECT player_id FROM players
            WHERE group_id = ?
            AND player_id IN ({placeholders})
            """,
            (group_id, *player_ids),
        ).fetchall()

        if {row["player_id"] for row in registered} != set(player_ids):
            raise ValueError(
                "One or more selected players are not registered in this group."
            )

        code = None

        for _ in range(10):
            candidate = (
                "PB-" + datetime.now().strftime("%y%m%d")
                + "-" + secrets.token_hex(2).upper()
            )
            exists = db.execute(
                "SELECT 1 FROM tournaments WHERE group_id=? AND tournament_code=?",
                (group_id, candidate),
            ).fetchone()

            if not exists:
                code = candidate
                break

        if not code:
            raise RuntimeError("Could not allocate a tournament ID.")

        cursor = db.execute(
            """
            INSERT INTO tournaments (
                group_id, tournament_code, tournament_name,
                format, scoring_type, revenge_round, rest_fairness,
                americano_schedule, points_target, court_count, status,
                created_by
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
            """,
            (
                group_id,
                code,
                tournament_name + " " + code,
                tournament_format,
                scoring_type,
                int(bool(revenge_round)),
                int(bool(rest_fairness)),
                americano_schedule if tournament_format == "americano_doubles"
                else "all_combinations",
                points_target,
                court_count,
                created_by,
            ),
        )

        tournament_id = cursor.lastrowid

        db.executemany(
            """
            INSERT INTO tournament_players (tournament_id, player_id)
            VALUES (?, ?)
            """,
            [(tournament_id, p) for p in player_ids],
        )

        db.executemany(
            """
            INSERT INTO matches (
                tournament_id, match_number, round_number, court_number,
                player_a1, player_a2, player_b1, player_b2
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    tournament_id,
                    f["match_number"],
                    f.get("round_number", 1),
                    f["court_number"],
                    f["player_a1"],
                    f["player_a2"],
                    f["player_b1"],
                    f["player_b2"],
                )
                for f in fixtures
            ],
        )

    return {
        "tournament_id": tournament_id,
        "code": code,
        "format": tournament_format,
        "scoring_type": scoring_type,
        "revenge_round": bool(revenge_round),
        "rest_fairness": bool(rest_fairness),
        "americano_schedule": (
            americano_schedule
            if tournament_format == "americano_doubles"
            else "all_combinations"
        ),
        "match_count": len(fixtures),
        "player_count": len(player_ids),
        "court_count": court_count,
        "points_target": points_target,
        "fixtures": fixtures,
    }


def get_tournament(group_id, code):
    with connect() as db:
        row = db.execute(
            """
            SELECT * FROM tournaments
            WHERE group_id = ? AND tournament_code = ?
            """,
            (group_id, code.upper()),
        ).fetchone()

    return dict(row) if row else None


def list_tournaments(group_id):
    with connect() as db:
        rows = db.execute(
            """
            SELECT t.*,
                   (SELECT COUNT(*) FROM tournament_players tp
                    WHERE tp.tournament_id = t.tournament_id) AS player_count,
                   (SELECT COUNT(*) FROM matches m
                    WHERE m.tournament_id = t.tournament_id) AS match_count
            FROM tournaments t
            WHERE t.group_id = ?
            ORDER BY t.tournament_id DESC
            """,
            (group_id,),
        ).fetchall()

    return [dict(row) for row in rows]


def get_fixtures(group_id, code):
    with connect() as db:
        tournament = db.execute(
            """
            SELECT * FROM tournaments
            WHERE group_id = ? AND tournament_code = ?
            """,
            (group_id, code.upper()),
        ).fetchone()

        if not tournament:
            return None, []

        rows = db.execute(
            """
            SELECT m.*, t.format, t.scoring_type,
                   CASE
                       WHEN t.format = 'americano_doubles'
                            AND t.revenge_round = 1
                            AND m.round_number > (
                                SELECT MAX(m2.round_number) / 2
                                FROM matches m2
                                WHERE m2.tournament_id = m.tournament_id
                            )
                       THEN 1 ELSE 0
                   END AS is_revenge,
                                      a.display_name AS team_a1,
                   b.display_name AS team_a2,
                   c.display_name AS team_b1,
                   d.display_name AS team_b2,
                   f.forfeiting_side,
                   f.reason AS forfeit_reason,
                   ab.reason AS abandonment_reason
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            LEFT JOIN match_forfeits f ON f.match_id = m.match_id
            LEFT JOIN match_abandonments ab ON ab.match_id = m.match_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE m.tournament_id = ?
            ORDER BY m.match_number
            """,
            (tournament["tournament_id"],),
        ).fetchall()

    return dict(tournament), [dict(row) for row in rows]



def record_forfeit(group_id, code, match_number, forfeiting_side,
                   submitted_by=None, reason=None):
    """Record an admin-declared forfeit without inventing a match score."""
    side = str(forfeiting_side).strip().upper()
    if side not in ("A", "B"):
        raise ValueError("Forfeiting side must be A or B.")

    code = str(code).strip().upper()
    match_number = int(match_number)
    reason = (str(reason).strip() if reason else None) or None

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        row = db.execute("""
            SELECT m.match_id, m.status, m.tournament_id,
                   t.tournament_code, t.status AS tournament_status
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            WHERE t.group_id = ?
              AND t.tournament_code = ?
              AND m.match_number = ?
        """, (group_id, code, match_number)).fetchone()

        if not row:
            raise ValueError(
                f"Match {match_number} was not found in tournament {code}."
            )
        if row["tournament_status"] != "active":
            raise ValueError("Forfeits can only be recorded in an active tournament.")
        if row["status"] != "scheduled":
            raise ValueError("This match is not pending; it already has a result.")

        db.execute("""
            INSERT INTO match_forfeits (
                match_id, forfeiting_side, reason, submitted_by
            ) VALUES (?, ?, ?, ?)
        """, (row["match_id"], side, reason, submitted_by))

        db.execute("""
            UPDATE matches
            SET status = 'forfeited'
            WHERE match_id = ? AND status = 'scheduled'
        """, (row["match_id"],))

        db.execute("""
            INSERT INTO match_forfeit_audit (
                match_id, action, forfeiting_side, reason, submitted_by
            ) VALUES (?, 'recorded', ?, ?, ?)
        """, (row["match_id"], side, reason, submitted_by))

        remaining = db.execute("""
            SELECT COUNT(*) FROM matches
            WHERE tournament_id = ? AND status = 'scheduled'
        """, (row["tournament_id"],)).fetchone()[0]

        if remaining == 0:
            db.execute("""
                UPDATE tournaments
                SET status = 'completed',
                    completed_at = CURRENT_TIMESTAMP
                WHERE tournament_id = ?
            """, (row["tournament_id"],))

    tournament, fixtures = get_fixtures(group_id, code)
    match = next(
        item for item in fixtures
        if item["match_number"] == match_number
    )
    match["forfeiting_side"] = side
    match["forfeit_reason"] = reason

    next_match = next(
        (item for item in fixtures if item["status"] == "scheduled"),
        None,
    )

    return {
        "tournament_code": code,
        "match": match,
        "next_match": next_match,
        "completed": next_match is None,
        "forfeiting_side": side,
        "leaderboard": get_leaderboard(group_id, code),
    }


def reverse_forfeit(group_id, code, match_number, submitted_by=None):
    """Reverse a forfeit and make its fixture pending again."""
    code = str(code).strip().upper()
    match_number = int(match_number)

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        row = db.execute("""
            SELECT m.match_id, m.tournament_id, m.status,
                   t.status AS tournament_status,
                   f.forfeiting_side, f.reason
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN match_forfeits f ON f.match_id = m.match_id
            WHERE t.group_id = ?
              AND t.tournament_code = ?
              AND m.match_number = ?
        """, (group_id, code, match_number)).fetchone()

        if not row or row["status"] != "forfeited":
            raise ValueError("No recorded forfeit exists for that match.")

        db.execute("""
            UPDATE matches
            SET status = 'scheduled'
            WHERE match_id = ? AND status = 'forfeited'
        """, (row["match_id"],))

        db.execute("""
            DELETE FROM match_forfeits WHERE match_id = ?
        """, (row["match_id"],))

        db.execute("""
            INSERT INTO match_forfeit_audit (
                match_id, action, forfeiting_side, reason, submitted_by
            ) VALUES (?, 'reversed', ?, ?, ?)
        """, (
            row["match_id"], row["forfeiting_side"],
            row["reason"], submitted_by,
        ))

        db.execute("""
            UPDATE tournaments
            SET status = 'active', completed_at = NULL
            WHERE tournament_id = ?
        """, (row["tournament_id"],))

    return {
        "tournament_code": code,
        "match_number": match_number,
        "status": "scheduled",
    }


def forfeit_remaining_matches(
    group_id, code, forfeits, submitted_by=None,
    reason="Remaining matches forfeited",
):
    """Forfeit every pending fixture atomically.

    forfeits maps match_number to forfeiting side ('A' or 'B').
    Every currently scheduled fixture must be included.
    """
    code = str(code).strip().upper()
    selections = {
        int(number): str(side).strip().upper()
        for number, side in forfeits.items()
    }

    if not selections or any(side not in ("A", "B")
                             for side in selections.values()):
        raise ValueError("Select Side A or Side B for every remaining match.")

    reason = (str(reason).strip() if reason else None) or None

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        tournament = db.execute("""
            SELECT tournament_id, status
            FROM tournaments
            WHERE group_id = ? AND tournament_code = ?
        """, (group_id, code)).fetchone()

        if not tournament or tournament["status"] != "active":
            raise ValueError("Bulk forfeits require an active tournament.")

        pending = db.execute("""
            SELECT match_id, match_number
            FROM matches
            WHERE tournament_id = ? AND status = 'scheduled'
            ORDER BY match_number
        """, (tournament["tournament_id"],)).fetchall()

        expected = {row["match_number"] for row in pending}
        if not expected:
            raise ValueError("There are no remaining scheduled matches.")
        if set(selections) != expected:
            raise ValueError(
                "The pending fixtures changed. Refresh and select every match again."
            )

        for row in pending:
            side = selections[row["match_number"]]

            db.execute("""
                INSERT INTO match_forfeits (
                    match_id, forfeiting_side, reason, submitted_by
                ) VALUES (?, ?, ?, ?)
            """, (row["match_id"], side, reason, submitted_by))

            updated = db.execute("""
                UPDATE matches SET status = 'forfeited'
                WHERE match_id = ? AND status = 'scheduled'
            """, (row["match_id"],))

            if updated.rowcount != 1:
                raise ValueError("A fixture changed during bulk forfeit.")

            db.execute("""
                INSERT INTO match_forfeit_audit (
                    match_id, action, forfeiting_side, reason, submitted_by
                ) VALUES (?, 'recorded', ?, ?, ?)
            """, (row["match_id"], side, reason, submitted_by))

        db.execute("""
            UPDATE tournaments
            SET status = 'completed', completed_at = CURRENT_TIMESTAMP
            WHERE tournament_id = ?
        """, (tournament["tournament_id"],))

    return {
        "tournament_code": code,
        "forfeited_count": len(pending),
        "completed": True,
    }


def abandon_remaining_matches(
    group_id, code, submitted_by=None,
    reason="Insufficient lighting",
):
    """Abandon all pending fixtures without awarding wins or losses."""
    code = str(code).strip().upper()
    reason = (str(reason).strip() if reason else None) or None

    if not reason:
        raise ValueError("An abandonment reason is required.")

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        tournament = db.execute("""
            SELECT tournament_id, status
            FROM tournaments
            WHERE group_id = ? AND tournament_code = ?
        """, (group_id, code)).fetchone()

        if not tournament or tournament["status"] != "active":
            raise ValueError("Abandonment requires an active tournament.")

        pending = db.execute("""
            SELECT match_id
            FROM matches
            WHERE tournament_id = ? AND status = 'scheduled'
            ORDER BY match_number
        """, (tournament["tournament_id"],)).fetchall()

        if not pending:
            raise ValueError("There are no remaining scheduled matches.")

        for row in pending:
            db.execute("""
                INSERT INTO match_abandonments (
                    match_id, reason, submitted_by
                ) VALUES (?, ?, ?)
            """, (row["match_id"], reason, submitted_by))

            updated = db.execute("""
                UPDATE matches SET status = 'abandoned'
                WHERE match_id = ? AND status = 'scheduled'
            """, (row["match_id"],))

            if updated.rowcount != 1:
                raise ValueError("A fixture changed during abandonment.")

        db.execute("""
            UPDATE tournaments
            SET status = 'abandoned', completed_at = CURRENT_TIMESTAMP
            WHERE tournament_id = ?
        """, (tournament["tournament_id"],))

    return {
        "tournament_code": code,
        "abandoned_count": len(pending),
        "reason": reason,
        "completed": False,
        "abandoned": True,
        "status": "abandoned",
    }


def get_active_tournaments(group_id):
    with connect() as db:
        rows = db.execute("""
            SELECT * FROM tournaments
            WHERE group_id = ? AND status = 'active'
            ORDER BY tournament_id
        """, (group_id,)).fetchall()
    return [dict(row) for row in rows]


def get_next_match(group_id, code=None):
    with connect() as db:
        if code:
            tournament = db.execute("""
                SELECT * FROM tournaments
                WHERE group_id = ? AND tournament_code = ?
                  AND status = 'active'
            """, (group_id, code.upper())).fetchone()
        else:
            rows = db.execute("""
                SELECT * FROM tournaments
                WHERE group_id = ? AND status = 'active'
                ORDER BY tournament_id
            """, (group_id,)).fetchall()

            if len(rows) != 1:
                raise ValueError(
                    "There must be exactly one active tournament. "
                    "Please provide its tournament code."
                )
            tournament = rows[0]

        if not tournament:
            raise ValueError("No active tournament found with that code.")

        match = db.execute("""
            SELECT m.*, t.format, t.scoring_type,
                   CASE
                       WHEN t.format = 'americano_doubles'
                            AND t.revenge_round = 1
                            AND m.round_number > (
                                SELECT MAX(m2.round_number) / 2
                                FROM matches m2
                                WHERE m2.tournament_id = m.tournament_id
                            )
                       THEN 1 ELSE 0
                   END AS is_revenge,
                                      a.display_name AS team_a1,
                   b.display_name AS team_a2,
                   c.display_name AS team_b1,
                   d.display_name AS team_b2
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE m.tournament_id = ? AND m.status = 'scheduled'
            ORDER BY m.match_number
            LIMIT 1
        """, (tournament["tournament_id"],)).fetchone()

    return dict(tournament), dict(match) if match else None


def save_match_announcement(chat_id, message_id, match_id):
    with connect() as db:
        db.execute("""
            INSERT INTO match_announcements (chat_id, message_id, match_id)
            VALUES (?, ?, ?)
            ON CONFLICT(match_id) DO UPDATE SET
                chat_id = excluded.chat_id,
                message_id = excluded.message_id
        """, (chat_id, message_id, match_id))


def get_match_by_announcement(chat_id, message_id):
    with connect() as db:
        row = db.execute("""
            SELECT m.*, t.group_id, t.tournament_code, t.status AS tournament_status,
                   t.points_target, t.format, t.scoring_type,
                   CASE
                       WHEN t.format = 'americano_doubles'
                            AND t.revenge_round = 1
                            AND m.round_number > (
                                SELECT MAX(m2.round_number) / 2
                                FROM matches m2
                                WHERE m2.tournament_id = m.tournament_id
                            )
                       THEN 1 ELSE 0
                   END AS is_revenge,
                                      a.display_name AS team_a1,
                   b.display_name AS team_a2,
                   c.display_name AS team_b1,
                   d.display_name AS team_b2
            FROM match_announcements x
            JOIN matches m ON m.match_id = x.match_id
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE x.chat_id = ? AND x.message_id = ?
        """, (chat_id, message_id)).fetchone()
    return dict(row) if row else None



def get_leaderboard(group_id, code):
    with connect() as db:
        tournament = db.execute("""
            SELECT tournament_id, format
            FROM tournaments
            WHERE group_id = ? AND tournament_code = ?
        """, (group_id, code.upper())).fetchone()

        if not tournament:
            raise ValueError("Tournament not found.")

        tournament_id = tournament["tournament_id"]
        tournament_format = tournament["format"]

        players = db.execute("""
            SELECT p.player_id, p.display_name
            FROM tournament_players tp
            JOIN players p ON p.player_id = tp.player_id
            WHERE tp.tournament_id = ?
            ORDER BY p.display_name COLLATE NOCASE
        """, (tournament_id,)).fetchall()

        matches = db.execute("""
            SELECT m.player_a1, m.player_a2, m.player_b1, m.player_b2,
                   m.score_a, m.score_b, m.status,
                   f.forfeiting_side
            FROM matches m
            LEFT JOIN match_forfeits f ON f.match_id = m.match_id
            WHERE m.tournament_id = ?
              AND m.status IN ('completed', 'forfeited')
            ORDER BY m.match_number
        """, (tournament_id,)).fetchall()

        fixtures = db.execute("""
            SELECT player_a1, player_a2, player_b1, player_b2
            FROM matches
            WHERE tournament_id = ?
            ORDER BY match_number
        """, (tournament_id,)).fetchall()

    names = {p["player_id"]: p["display_name"] for p in players}

    # Keep the historical Americano calculation and sort order unchanged.
    if tournament_format == "americano_doubles":
        rows = []
        for match in matches:
            if match["status"] == "forfeited":
                a_won = match["forfeiting_side"] == "B"
                b_won = not a_won
                rows.extend([
                    (match["player_a1"], None, None, a_won),
                    (match["player_a2"], None, None, a_won),
                    (match["player_b1"], None, None, b_won),
                    (match["player_b2"], None, None, b_won),
                ])
                continue

            if match["score_a"] is None or match["score_b"] is None:
                continue

            a_won = match["score_a"] > match["score_b"]
            b_won = match["score_b"] > match["score_a"]

            rows.extend([
                (match["player_a1"], match["score_a"], match["score_b"], a_won),
                (match["player_a2"], match["score_a"], match["score_b"], a_won),
                (match["player_b1"], match["score_b"], match["score_a"], b_won),
                (match["player_b2"], match["score_b"], match["score_a"], b_won),
            ])

        stats = {
            p["player_id"]: {
                "player": p["display_name"],
                "mp": 0, "w": 0, "l": 0, "pf": 0, "pa": 0,
            }
            for p in players
        }

        for player_id, scored, conceded, won in rows:
            s = stats[player_id]
            s["mp"] += 1
            if scored is not None and conceded is not None:
                s["pf"] += scored
                s["pa"] += conceded
            if won:
                s["w"] += 1
            else:
                s["l"] += 1

        result = []
        for s in stats.values():
            s["gd"] = s["pf"] - s["pa"]
            s["win_pct"] = (
                round((s["w"] / s["mp"]) * 100, 1) if s["mp"] else 0.0
            )
            result.append(s)

        result.sort(
            key=lambda s: (s["gd"], s["pf"], s["w"]),
            reverse=True,
        )

        previous_key = None
        rank = 0
        for index, s in enumerate(result, start=1):
            current_key = (s["gd"], s["pf"], s["w"])
            if current_key != previous_key:
                rank = index
            s["rank"] = rank
            previous_key = current_key

        return result

    # Build individual Singles entries or fixed-team entries.
    stats = {}

    if tournament_format == "singles":
        for player in players:
            stats[player["player_id"]] = {
                "player": player["display_name"],
                "mp": 0, "w": 0, "l": 0, "pf": 0, "pa": 0,
                "opponents": {},
            }

        for match in matches:
            a = match["player_a1"]
            b = match["player_b1"]
            if a == b:
                raise ValueError("Invalid Singles fixture: a player faces themselves.")

            score_a, score_b = match["score_a"], match["score_b"]

            if match["status"] == "forfeited":
                a_won = match["forfeiting_side"] == "B"
                outcomes = (
                    (a, b, None, None, a_won),
                    (b, a, None, None, not a_won),
                )
            else:
                if score_a is None or score_b is None:
                    continue
                outcomes = (
                    (a, b, score_a, score_b, score_a > score_b),
                    (b, a, score_b, score_a, score_b > score_a),
                )

            for player_id, opponent_id, scored, conceded, won in outcomes:
                s = stats[player_id]
                s["mp"] += 1
                if scored is not None and conceded is not None:
                    s["pf"] += scored
                    s["pa"] += conceded
                    point_difference = scored - conceded
                else:
                    point_difference = 0

                s["w" if won else "l"] += 1
                opp = s["opponents"].setdefault(
                    opponent_id, {"w": 0, "gd": 0}
                )
                opp["w"] += int(won)
                opp["gd"] += point_difference

    elif tournament_format == "fixed_doubles":
        team_members = set()

        for match in fixtures:
            team_members.add(tuple(sorted((
                match["player_a1"], match["player_a2"]
            ))))
            team_members.add(tuple(sorted((
                match["player_b1"], match["player_b2"]
            ))))

        # Every registered player must belong to exactly one fixed team.
        member_team = {}
        for team in team_members:
            if len(team) != 2 or team[0] == team[1]:
                raise ValueError("Invalid Fixed Doubles team in tournament fixtures.")
            for player_id in team:
                if player_id in member_team and member_team[player_id] != team:
                    raise ValueError(
                        f"Fixed Doubles team changed for {names.get(player_id, player_id)}."
                    )
                member_team[player_id] = team

        if set(member_team) != set(names):
            raise ValueError(
                "Fixed Doubles fixtures do not contain every registered player."
            )

        for team in team_members:
            label = f"{names[team[0]]} & {names[team[1]]}"
            stats[team] = {
                "player": label,
                "members": team,
                "mp": 0, "w": 0, "l": 0, "pf": 0, "pa": 0,
                "opponents": {},
            }

        for match in matches:
            team_a = tuple(sorted((
                match["player_a1"], match["player_a2"]
            )))
            team_b = tuple(sorted((
                match["player_b1"], match["player_b2"]
            )))
            score_a, score_b = match["score_a"], match["score_b"]

            if match["status"] == "forfeited":
                a_won = match["forfeiting_side"] == "B"
                outcomes = (
                    (team_a, team_b, None, None, a_won),
                    (team_b, team_a, None, None, not a_won),
                )
            else:
                if score_a is None or score_b is None:
                    continue
                outcomes = (
                    (team_a, team_b, score_a, score_b, score_a > score_b),
                    (team_b, team_a, score_b, score_a, score_b > score_a),
                )

            for team, opponent, scored, conceded, won in outcomes:
                s = stats[team]
                s["mp"] += 1
                if scored is not None and conceded is not None:
                    s["pf"] += scored
                    s["pa"] += conceded
                    point_difference = scored - conceded
                else:
                    point_difference = 0

                s["w" if won else "l"] += 1
                opp = s["opponents"].setdefault(
                    opponent, {"w": 0, "gd": 0}
                )
                opp["w"] += int(won)
                opp["gd"] += point_difference

    else:
        raise ValueError(f"Unsupported tournament format: {tournament_format}")

    # Apply the agreed new-format tie-break sequence:
    # wins, head-to-head wins, overall GD, head-to-head GD,
    # GD against opponents in current strength order, total points scored.
    for s in stats.values():
        s["gd"] = s["pf"] - s["pa"]
        s["win_pct"] = (
            round((s["w"] / s["mp"]) * 100, 1) if s["mp"] else 0.0
        )

    entries = list(stats.items())
    entries.sort(
        key=lambda item: (
            -item[1]["w"],
            -item[1]["gd"],
            -item[1]["pf"],
            item[1]["player"].casefold(),
        )
    )

    # Head-to-head is evaluated within each group tied on total wins.
    win_groups = {}
    for identity, s in entries:
        win_groups.setdefault(s["w"], []).append(identity)

    def ranking_key(identity, tied_identities):
        s = stats[identity]
        h2h_w = sum(
            s["opponents"].get(opponent, {}).get("w", 0)
            for opponent in tied_identities if opponent != identity
        )
        h2h_gd = sum(
            s["opponents"].get(opponent, {}).get("gd", 0)
            for opponent in tied_identities if opponent != identity
        )

        # USA Pickleball 2026 Rule 15.B.4.e:
        # Compare point differential against the opponent(s) with
        # the next-highest number of match wins.
        other_win_counts = {
            stats[other]["w"]
            for other in stats
            if other != identity
        }

        higher_win_counts = [
            wins for wins in other_win_counts if wins > s["w"]
        ]

        if higher_win_counts:
            next_highest_wins = min(higher_win_counts)
        else:
            lower_win_counts = [
                wins for wins in other_win_counts if wins < s["w"]
            ]
            next_highest_wins = (
                max(lower_win_counts) if lower_win_counts else None
            )

        next_highest_opponents = (
            [
                other for other in stats
                if other != identity
                and stats[other]["w"] == next_highest_wins
            ]
            if next_highest_wins is not None
            else []
        )

        next_opponent_gd = sum(
            s["opponents"].get(other, {}).get("gd", 0)
            for other in next_highest_opponents
        )

        return (
            h2h_w,
            s["gd"],
            h2h_gd,
            next_opponent_gd,
            s["pf"],
        )

    result = []
    for win_count in sorted(win_groups, reverse=True):
        tied = win_groups[win_count]
        tied.sort(
            key=lambda identity: (
                ranking_key(identity, tied),
                stats[identity]["player"].casefold(),
            ),
            reverse=True,
        )
        result.extend(stats[identity] for identity in tied)

    previous_key = None
    rank = 0
    for index, s in enumerate(result, start=1):
        # Equal full sporting tie-break values share the same rank.
        identity = next(
            key for key, value in stats.items() if value is s
        )
        current_key = (s["w"], ranking_key(identity, win_groups[s["w"]]))
        if current_key != previous_key:
            rank = index
        s["rank"] = rank
        s.pop("opponents", None)
        previous_key = current_key

    return result


def set_tournament_simulation(group_id, code, is_simulation=True):
    """Mark a terminal tournament as a simulation, or remove that marker."""
    code = str(code).strip().upper()
    if not code:
        raise ValueError("A tournament code is required.")

    value = 1 if is_simulation else 0

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""
            SELECT status FROM tournaments
            WHERE group_id = ? AND tournament_code = ?
        """, (group_id, code)).fetchone()

        if row is None:
            raise ValueError("Tournament not found in this group.")

        if row["status"] not in ("completed", "abandoned", "cancelled"):
            raise ValueError(
                "Only completed, abandoned or cancelled tournaments "
                "can be marked as simulations."
            )

        db.execute("""
            UPDATE tournaments SET is_simulation = ?
            WHERE group_id = ? AND tournament_code = ?
        """, (value, group_id, code))

    return bool(value)


def delete_tournament(group_id, code):
    """Permanently delete one tournament and all tournament-owned records."""
    code = str(code).strip().upper()
    if not code:
        raise ValueError("A tournament code is required.")

    with connect() as db:
        # Serialize deletion and all dependent-row cleanup as one transaction.
        db.execute("BEGIN IMMEDIATE")

        tournament = db.execute(
            """
            SELECT tournament_id, tournament_code, tournament_name, status, is_simulation
            FROM tournaments
            WHERE group_id = ? AND tournament_code = ?
            """,
            (group_id, code),
        ).fetchone()

        if tournament is None:
            raise ValueError("Tournament not found in this group.")

        if (tournament["status"] in ("completed", "abandoned")
                and not tournament["is_simulation"]):
            raise ValueError(
                "Completed and abandoned tournaments are protected. "
                "An admin must mark the tournament as a simulation first."
            )

        tournament_id = tournament["tournament_id"]

        # Remember whether this group already had a historical baseline.
        baseline_exists = db.execute(
            "SELECT 1 FROM achievement_baselines WHERE group_id=?",
            (group_id,),
        ).fetchone() is not None

        counts = db.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM matches
               WHERE tournament_id = ?) AS matches,
              (SELECT COUNT(*) FROM score_audit sa
               JOIN matches m ON m.match_id = sa.match_id
               WHERE m.tournament_id = ?) AS score_audit,
              (SELECT COUNT(*) FROM match_announcements ma
               JOIN matches m ON m.match_id = ma.match_id
               WHERE m.tournament_id = ?) AS announcements,
              (SELECT COUNT(*) FROM tournament_players
               WHERE tournament_id = ?) AS registrations
            """,
            (tournament_id,) * 4,
        ).fetchone()

        # Foreign keys use NO ACTION, so children must be deleted first.
        db.execute(
            """
            DELETE FROM match_announcements
            WHERE match_id IN (
                SELECT match_id FROM matches WHERE tournament_id = ?
            )
            """,
            (tournament_id,),
        )
        db.execute(
            """
            DELETE FROM match_abandonments
            WHERE match_id IN (
                SELECT match_id FROM matches WHERE tournament_id = ?
            )
            """,
            (tournament_id,),
        )
        db.execute(
            """
            DELETE FROM score_audit
            WHERE match_id IN (
                SELECT match_id FROM matches WHERE tournament_id = ?
            )
            """,
            (tournament_id,),
        )
        db.execute(
            "DELETE FROM matches WHERE tournament_id = ?",
            (tournament_id,),
        )
        db.execute(
            "DELETE FROM tournament_players WHERE tournament_id = ?",
            (tournament_id,),
        )
        cursor = db.execute(
            "DELETE FROM tournaments WHERE tournament_id = ? AND group_id = ?",
            (tournament_id, group_id),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Tournament deletion did not affect exactly one row.")

        # Achievement awards are derived from the group's full history.
        # Clear them all so deleted-tournament records cannot survive.
        db.execute(
            "DELETE FROM achievement_awards WHERE group_id=?",
            (group_id,),
        )
        db.execute(
            "DELETE FROM achievement_baselines WHERE group_id=?",
            (group_id,),
        )

        result = {
            "tournament_code": code,
            "tournament_name": tournament["tournament_name"],
            "matches": counts["matches"],
            "score_audit": counts["score_audit"],
            "announcements": counts["announcements"],
            "registrations": counts["registrations"],
        }

    # Rebuild silently, but only if the group had already been initialized.
    # This happens after the deletion transaction has committed.
    if baseline_exists:
        from achievements import initialize_baseline
        initialize_baseline(group_id)

    return result

def record_score(group_id, score_a, score_b, submitted_by=None,
                 code=None, match_id=None, expected_live_revision=None):
    score_a = int(score_a)
    score_b = int(score_b)

    if score_a < 0 or score_b < 0:
        raise ValueError("Scores cannot be negative.")
    if score_a == score_b:
        raise ValueError("A match cannot end in a tie.")

    with connect() as db:
        # Serialize score submissions before reading the match state.
        db.execute("BEGIN IMMEDIATE")
        if expected_live_revision is not None:
            if not _can_submit_score_db(db, group_id, submitted_by):
                raise PermissionError(
                    "You are not authorized to finalize live scores."
                )


        if match_id is not None:
            row = db.execute("""
                SELECT m.*, t.group_id, t.tournament_code,
                       t.points_target, t.format, t.scoring_type,
                       t.status AS tournament_status
                FROM matches m
                JOIN tournaments t ON t.tournament_id = m.tournament_id
                WHERE m.match_id = ? AND t.group_id = ?
            """, (match_id, group_id)).fetchone()

            if row and code and row["tournament_code"].upper() != code.upper():
                row = None
        else:
            if code:
                tournament = db.execute("""
                    SELECT * FROM tournaments
                    WHERE group_id = ? AND tournament_code = ?
                      AND status = 'active'
                """, (group_id, code.upper())).fetchone()
            else:
                active = db.execute("""
                    SELECT * FROM tournaments
                    WHERE group_id = ? AND status = 'active'
                """, (group_id,)).fetchall()
                if len(active) != 1:
                    raise ValueError(
                        "Multiple or no active tournaments. "
                        "Include the tournament code with your score."
                    )
                tournament = active[0]

            if not tournament:
                raise ValueError("Active tournament not found.")

            row = db.execute("""
                SELECT m.*, t.group_id, t.tournament_code,
                       t.points_target, t.format, t.scoring_type,
                       t.status AS tournament_status
                FROM matches m
                JOIN tournaments t ON t.tournament_id = m.tournament_id
                WHERE m.tournament_id = ? AND m.status = 'scheduled'
                ORDER BY m.match_number
                LIMIT 1
            """, (tournament["tournament_id"],)).fetchone()

        if not row:
            raise ValueError("Match not found.")
        if row["tournament_status"] != "active":
            raise ValueError("This tournament is not active.")
        if row["status"] != "scheduled":
            raise ValueError("This match already has a recorded result.")

        if expected_live_revision is not None:
            live = db.execute("""
                SELECT score_a, score_b, revision, status
                FROM match_live_scores
                WHERE match_id = ?
            """, (row["match_id"],)).fetchone()

            if (
                not live
                or live["status"] != "active"
                or live["revision"] != expected_live_revision
                or live["score_a"] != score_a
                or live["score_b"] != score_b
            ):
                raise ValueError(
                    "The live score changed during confirmation. "
                    "Please review the latest score and confirm again."
                )

        target = row["points_target"]
        tournament_format = row["format"]

        if tournament_format in ("singles", "fixed_doubles"):
            winner_score = max(score_a, score_b)
            loser_score = min(score_a, score_b)

            if winner_score < target or winner_score - loser_score < 2:
                raise ValueError(
                    f"Invalid score. The winner must reach at least "
                    f"{target} points and lead by at least 2 points."
                )
        else:
            # Preserve the existing Americano scoring rules.
            if max(score_a, score_b) != target or min(score_a, score_b) >= target:
                raise ValueError(
                    f"Invalid score. One team must reach exactly {target}, "
                    f"and the other team must score less."
                )

        cursor = db.execute("""
            UPDATE matches
            SET score_a = ?, score_b = ?,
                status = 'completed', played_at = CURRENT_TIMESTAMP
            WHERE match_id = ? AND status = 'scheduled'
        """, (score_a, score_b, row["match_id"]))

        if cursor.rowcount != 1:
            raise ValueError("This match already has a recorded result.")

        db.execute("""
            INSERT INTO score_audit (
                match_id, submitted_by, new_score_a, new_score_b, action
            ) VALUES (?, ?, ?, ?, 'submitted')
        """, (row["match_id"], submitted_by, score_a, score_b))

        # Finalize the provisional session in this same transaction.
        # If this fails, the official result and audit also roll back.
        if expected_live_revision is not None:
            final_revision = expected_live_revision + 1

            cursor = db.execute("""
                UPDATE match_live_scores
                SET status = 'finalized',
                    revision = ?,
                    updated_by = ?,
                    updated_at = CURRENT_TIMESTAMP,
                    finalized_at = CURRENT_TIMESTAMP
                WHERE match_id = ?
                  AND status = 'active'
                  AND revision = ?
                  AND score_a = ?
                  AND score_b = ?
            """, (
                final_revision,
                submitted_by,
                row["match_id"],
                expected_live_revision,
                score_a,
                score_b,
            ))

            if cursor.rowcount != 1:
                raise ValueError(
                    "The live score changed during finalization. "
                    "Please review it and confirm again."
                )

            db.execute("""
                INSERT INTO match_live_score_events (
                    match_id, revision, action,
                    old_score_a, old_score_b,
                    new_score_a, new_score_b,
                    actor_telegram_id
                ) VALUES (?, ?, 'finalized', ?, ?, ?, ?, ?)
            """, (
                row["match_id"],
                final_revision,
                score_a,
                score_b,
                score_a,
                score_b,
                submitted_by,
            ))

        remaining = db.execute("""
            SELECT COUNT(*) FROM matches
            WHERE tournament_id = ? AND status = 'scheduled'
        """, (row["tournament_id"],)).fetchone()[0]

        if remaining == 0:
            db.execute("""
                UPDATE tournaments
                SET status = 'completed', completed_at = CURRENT_TIMESTAMP
                WHERE tournament_id = ?
            """, (row["tournament_id"],))

        match = db.execute("""
            SELECT m.*, t.format, t.scoring_type,
                   CASE
                       WHEN t.format = 'americano_doubles'
                            AND t.revenge_round = 1
                            AND m.round_number > (
                                SELECT MAX(m2.round_number) / 2
                                FROM matches m2
                                WHERE m2.tournament_id = m.tournament_id
                            )
                       THEN 1 ELSE 0
                   END AS is_revenge,
                                      a.display_name AS team_a1,
                   b.display_name AS team_a2,
                   c.display_name AS team_b1,
                   d.display_name AS team_b2
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE m.match_id = ?
        """, (row["match_id"],)).fetchone()

        next_row = db.execute("""
            SELECT m.*, t.format, t.scoring_type,
                   CASE
                       WHEN t.format = 'americano_doubles'
                            AND t.revenge_round = 1
                            AND m.round_number > (
                                SELECT MAX(m2.round_number) / 2
                                FROM matches m2
                                WHERE m2.tournament_id = m.tournament_id
                            )
                       THEN 1 ELSE 0
                   END AS is_revenge,
                                      a.display_name AS team_a1,
                   b.display_name AS team_a2,
                   c.display_name AS team_b1,
                   d.display_name AS team_b2
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            JOIN players a ON a.player_id = m.player_a1
            JOIN players b ON b.player_id = m.player_a2
            JOIN players c ON c.player_id = m.player_b1
            JOIN players d ON d.player_id = m.player_b2
            WHERE m.tournament_id = ? AND m.status = 'scheduled'
            ORDER BY m.match_number
            LIMIT 1
        """, (row["tournament_id"],)).fetchone()

        tournament_code = row["tournament_code"]

    return {
        "tournament_code": tournament_code,
        "match": dict(match),
        "next_match": dict(next_row) if next_row else None,
        "completed": next_row is None,
        "leaderboard": get_leaderboard(group_id, tournament_code),
    }



def _can_submit_score_db(db, group_id, telegram_user_id):
    """Check score permission inside the caller's database transaction."""
    if telegram_user_id is None:
        return False

    from chat_context import is_admin

    if is_admin(telegram_user_id):
        return True

    return db.execute("""
        SELECT 1 FROM players
        WHERE group_id = ? AND telegram_user_id = ?
          AND is_active = 1
        LIMIT 1
    """, (group_id, telegram_user_id)).fetchone() is not None


def _live_score_row(db, match_id, group_id=None):
    """Fetch a live score together with its match and tournament context."""
    sql = """
        SELECT ls.*, m.match_number, m.court_number, m.status AS match_status,
               t.tournament_code, t.format, t.scoring_type, t.points_target,
               t.status AS tournament_status, t.group_id
        FROM match_live_scores ls
        JOIN matches m ON m.match_id = ls.match_id
        JOIN tournaments t ON t.tournament_id = m.tournament_id
        WHERE ls.match_id = ?
    """
    params = [match_id]

    if group_id is not None:
        sql += " AND t.group_id = ?"
        params.append(group_id)

    row = db.execute(sql, params).fetchone()
    return dict(row) if row else None


def get_live_score(match_id, group_id=None):
    """Return the provisional live score for one match."""
    with connect() as db:
        return _live_score_row(db, match_id, group_id)


def set_live_score_message(group_id, match_id, chat_id, message_id):
    """Claim the Telegram message reference for an active live session.

    Returns the current state with message_claimed=True only when this
    call successfully claims the reference or repeats the same reference.
    """
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        state = _live_score_row(db, match_id, group_id)
        if not state:
            raise ValueError("Live score not found.")
        if state["status"] != "active":
            raise ValueError("This live-score session is no longer active.")

        claimed = False

        if (
            state["message_chat_id"] == chat_id
            and state["message_id"] == message_id
        ):
            claimed = True
        elif (
            state["message_chat_id"] is None
            and state["message_id"] is None
        ):
            cursor = db.execute("""
                UPDATE match_live_scores
                SET message_chat_id = ?, message_id = ?
                WHERE match_id = ? AND status = 'active'
                  AND message_chat_id IS NULL AND message_id IS NULL
            """, (chat_id, message_id, match_id))
            claimed = cursor.rowcount == 1

        result = _live_score_row(db, match_id, group_id)
        result["message_claimed"] = claimed
        return result


def start_live_score(group_id, match_id, actor_telegram_id):
    """Start a provisional score session, independently for this match."""
    if not can_submit_score(group_id, actor_telegram_id):
        raise PermissionError("You are not authorized to update live scores.")

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not _can_submit_score_db(db, group_id, actor_telegram_id):
            raise PermissionError("You are not authorized to update live scores.")


        match = db.execute("""
            SELECT m.match_id, m.status, t.status AS tournament_status
            FROM matches m
            JOIN tournaments t ON t.tournament_id = m.tournament_id
            WHERE m.match_id = ? AND t.group_id = ?
        """, (match_id, group_id)).fetchone()

        if not match:
            raise ValueError("Match not found in this group.")
        if match["tournament_status"] != "active":
            raise ValueError("This tournament is not active.")
        if match["status"] != "scheduled":
            raise ValueError("This match does not accept a live score.")

        existing = db.execute("""
            SELECT status FROM match_live_scores WHERE match_id = ?
        """, (match_id,)).fetchone()

        if existing:
            if existing["status"] == "active":
                return _live_score_row(db, match_id, group_id)
            raise ValueError("This live-score session is no longer active.")

        db.execute("""
            INSERT INTO match_live_scores (
                match_id, started_by, updated_by
            ) VALUES (?, ?, ?)
        """, (match_id, actor_telegram_id, actor_telegram_id))

        db.execute("""
            INSERT INTO match_live_score_events (
                match_id, revision, action, old_score_a, old_score_b,
                new_score_a, new_score_b, actor_telegram_id
            ) VALUES (?, 0, 'started', 0, 0, 0, 0, ?)
        """, (match_id, actor_telegram_id))

        return _live_score_row(db, match_id, group_id)


def update_live_score(
    group_id, match_id, side, action, actor_telegram_id
):
    """Atomically add or subtract one point from one team's live score."""
    if side not in ("A", "B"):
        raise ValueError("Side must be A or B.")
    if action not in ("increment", "decrement"):
        raise ValueError("Action must be increment or decrement.")
    if not can_submit_score(group_id, actor_telegram_id):
        raise PermissionError("You are not authorized to update live scores.")

    delta = 1 if action == "increment" else -1

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not _can_submit_score_db(db, group_id, actor_telegram_id):
            raise PermissionError("You are not authorized to update live scores.")


        state = _live_score_row(db, match_id, group_id)
        if not state:
            raise ValueError("Live score not found.")
        if state["status"] != "active":
            raise ValueError("This live score is no longer active.")
        if state["tournament_status"] != "active":
            raise ValueError("This tournament is not active.")
        if state["match_status"] != "scheduled":
            raise ValueError("This match already has a recorded result.")

        old_a = state["score_a"]
        old_b = state["score_b"]
        new_a = old_a + delta if side == "A" else old_a
        new_b = old_b + delta if side == "B" else old_b

        if new_a < 0 or new_b < 0:
            raise ValueError("A score cannot go below zero.")

        revision = state["revision"] + 1

        db.execute("""
            UPDATE match_live_scores
            SET score_a = ?, score_b = ?, revision = ?,
                updated_by = ?, updated_at = CURRENT_TIMESTAMP
            WHERE match_id = ? AND status = 'active'
        """, (
            new_a, new_b, revision, actor_telegram_id, match_id
        ))

        db.execute("""
            INSERT INTO match_live_score_events (
                match_id, revision, action, side, delta,
                old_score_a, old_score_b, new_score_a, new_score_b,
                actor_telegram_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            match_id, revision, action, side, delta,
            old_a, old_b, new_a, new_b, actor_telegram_id
        ))

        return _live_score_row(db, match_id, group_id)


def undo_live_score(group_id, match_id, actor_telegram_id):
    """Undo the latest effective score action for this match."""
    if not can_submit_score(group_id, actor_telegram_id):
        raise PermissionError("You are not authorized to update live scores.")

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not _can_submit_score_db(db, group_id, actor_telegram_id):
            raise PermissionError("You are not authorized to update live scores.")


        state = _live_score_row(db, match_id, group_id)
        if not state:
            raise ValueError("Live score not found.")
        if state["status"] != "active":
            raise ValueError("This live score is no longer active.")
        if state["tournament_status"] != "active":
            raise ValueError("This tournament is not active.")
        if state["match_status"] != "scheduled":
            raise ValueError("This match already has a recorded result.")

        # Find the newest score-changing event that has not itself
        # already been undone. Undo events can also be undone.
        event = db.execute("""
            SELECT e.*
            FROM match_live_score_events e
            WHERE e.match_id = ?
              AND e.action IN ('increment', 'decrement', 'undo')
              AND e.delta != 0
              AND NOT EXISTS (
                  SELECT 1
                  FROM match_live_score_events u
                  WHERE u.undo_of_event_id = e.event_id
              )
            ORDER BY e.event_id DESC
            LIMIT 1
        """, (match_id,)).fetchone()

        if not event:
            raise ValueError("There are no score changes to undo.")

        old_a = state["score_a"]
        old_b = state["score_b"]
        delta = -event["delta"]
        side = event["side"]

        new_a = old_a + delta if side == "A" else old_a
        new_b = old_b + delta if side == "B" else old_b

        if new_a < 0 or new_b < 0:
            raise ValueError("Undo would create a negative score.")

        revision = state["revision"] + 1

        db.execute("""
            UPDATE match_live_scores
            SET score_a = ?, score_b = ?, revision = ?,
                updated_by = ?, updated_at = CURRENT_TIMESTAMP
            WHERE match_id = ? AND status = 'active'
        """, (
            new_a, new_b, revision, actor_telegram_id, match_id
        ))

        db.execute("""
            INSERT INTO match_live_score_events (
                match_id, revision, action, side, delta,
                old_score_a, old_score_b, new_score_a, new_score_b,
                actor_telegram_id, undo_of_event_id
            ) VALUES (?, ?, 'undo', ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            match_id, revision, side, delta,
            old_a, old_b, new_a, new_b,
            actor_telegram_id, event["event_id"]
        ))

        return _live_score_row(db, match_id, group_id)



def finalize_live_score(
    group_id, match_id, actor_telegram_id, expected_revision=None
):
    """Submit a live score only if the confirmed revision is still current."""
    if not can_submit_score(group_id, actor_telegram_id):
        raise PermissionError("You are not authorized to finalize live scores.")

    state = get_live_score(match_id, group_id)
    if not state:
        raise ValueError("Live score not found.")
    if state["status"] != "active":
        raise ValueError("This live score is no longer active.")
    if state["tournament_status"] != "active":
        raise ValueError("This tournament is not active.")
    if state["match_status"] != "scheduled":
        raise ValueError("This match already has a recorded result.")
    if (
        expected_revision is not None
        and state["revision"] != expected_revision
    ):
        raise ValueError(
            "The live score changed after confirmation. "
            "Review the latest score and confirm again."
        )

    score_a = state["score_a"]
    score_b = state["score_b"]

    # record_score owns the official scoring transaction and validation.
    result = record_score(
        group_id,
        score_a,
        score_b,
        submitted_by=actor_telegram_id,
        code=state["tournament_code"],
        match_id=match_id,
        expected_live_revision=(
            expected_revision
            if expected_revision is not None
            else state["revision"]
        ),
    )


    return result


def can_submit_score(group_id, telegram_user_id):
    """Return True for an active registered player or configured admin."""
    if telegram_user_id is None:
        return False

    from chat_context import is_admin

    if is_admin(telegram_user_id):
        return True

    with connect() as db:
        row = db.execute("""
            SELECT 1
            FROM players
            WHERE group_id = ?
              AND telegram_user_id = ?
              AND is_active = 1
            LIMIT 1
        """, (group_id, telegram_user_id)).fetchone()

    return row is not None
