import sys
import sqlite3
import shutil
from pathlib import Path
from datetime import datetime
from collections import Counter

sys.path.insert(0, str(Path.cwd() / "app"))

import database

GROUP_ID = -5107679666

PLAYERS = {
    "Bala": 1,
    "Sakthi": 2,
    "Rassoul": 3,
    "Kisore": 4,
    "Eswar": 5,
    "Jawahar": 6,
    "Shankar": 11,
    "Aashik": 12,
}

# round, court, player A1, player A2, player B1, player B2,
# score A, score B

DATA = [
    (1, 1, "Sakthi", "Kisore", "Eswar", "Rassoul", 11, 15),
    (1, 2, "Bala", "Jawahar", "Shankar", "Aashik", 12, 15),

    (2, 1, "Sakthi", "Rassoul", "Kisore", "Jawahar", 15, 14),
    (2, 2, "Eswar", "Aashik", "Bala", "Shankar", 10, 15),

    (3, 1, "Sakthi", "Jawahar", "Rassoul", "Aashik", 13, 15),
    (3, 2, "Kisore", "Shankar", "Eswar", "Bala", 15, 11),

    (4, 1, "Sakthi", "Aashik", "Jawahar", "Shankar", 10, 15),
    (4, 2, "Rassoul", "Bala", "Kisore", "Eswar", 13, 15),

    (5, 1, "Sakthi", "Shankar", "Aashik", "Bala", 15, 5),
    (5, 2, "Jawahar", "Eswar", "Rassoul", "Kisore", 15, 14),

    (6, 1, "Sakthi", "Bala", "Shankar", "Eswar", 7, 15),
    (6, 2, "Aashik", "Kisore", "Jawahar", "Rassoul", 9, 15),

    (7, 1, "Sakthi", "Eswar", "Bala", "Kisore", 11, 15),
    (7, 2, "Shankar", "Rassoul", "Aashik", "Jawahar", 15, 11),
]


def main():
    db_path = database.DB_PATH

    if not db_path.exists():
        raise RuntimeError(f"Database not found: {db_path}")

    # Verify source data before changing anything.
    if len(DATA) != 14:
        raise RuntimeError("Expected exactly 14 matches.")

    appearances = Counter()
    for row in DATA:
        for name in row[2:6]:
            appearances[name] += 1

    if set(appearances) != set(PLAYERS):
        raise RuntimeError("Player list mismatch.")

    if any(appearances[p] != 7 for p in PLAYERS):
        raise RuntimeError(f"Incorrect appearances: {appearances}")

    # Validate all players against the actual group.
    with database.connect() as db:
        for name, pid in PLAYERS.items():
            player = db.execute("""
                SELECT display_name, group_id
                FROM players WHERE player_id = ?
            """, (pid,)).fetchone()

            if not player:
                raise RuntimeError(f"Missing player: {name}")

            if player["display_name"].lower() != name.lower():
                raise RuntimeError(f"Player ID mismatch: {name}")

            if player["group_id"] != GROUP_ID:
                raise RuntimeError(f"Wrong group for {name}")

    print("\nTournament:")
    print("Americano Doubles")
    print("Date: 20 November 2026")
    print("Players: 8 | Rounds: 7 | Courts: 2")
    print("Matches: 14 | Target: 15")

    confirmation = input(
        "\nType CREATE to create and complete this tournament: "
    )

    if confirmation != "CREATE":
        print("Cancelled. Database unchanged.")
        return

    # SQLite-consistent backup.
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = db_path.with_name(
        f"tournament.before-americano-{timestamp}.db"
    )

    source = sqlite3.connect(str(db_path))
    destination = sqlite3.connect(str(backup))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()

    print(f"\nBackup created: {backup}")

    # Create through the application's native function.
    result = database.create_tournament(
        group_id=GROUP_ID,
        player_ids=list(PLAYERS.values()),
        court_count=2,
        points_target=15,
        tournament_format="americano_doubles",
        scoring_type="legacy",
        revenge_round=False,
        rest_fairness=True,
        americano_schedule="all_combinations",
    )

    tournament_id = result["tournament_id"]
    code = result["code"]

    print(f"\nCreated tournament ID: {tournament_id}")
    print(f"Tournament code: {code}")

    # Replace randomly generated fixtures with the exact schedule.
    fixtures = []

    for number, row in enumerate(DATA, start=1):
        rnd, court, a1, a2, b1, b2, sa, sb = row

        fixtures.append((
            tournament_id,
            number,
            rnd,
            court,
            PLAYERS[a1],
            PLAYERS[a2],
            PLAYERS[b1],
            PLAYERS[b2],
        ))

    with database.connect() as db:
        tournament = db.execute("""
            SELECT status FROM tournaments
            WHERE tournament_id = ? AND group_id = ?
        """, (tournament_id, GROUP_ID)).fetchone()

        if not tournament or tournament["status"] != "active":
            raise RuntimeError("New tournament is not active.")

        db.execute("""
            DELETE FROM matches WHERE tournament_id = ?
        """, (tournament_id,))

        db.executemany("""
            INSERT INTO matches (
                tournament_id, match_number, round_number,
                court_number, player_a1, player_a2,
                player_b1, player_b2
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, fixtures)

    print("\nExact fixture schedule inserted.")

    # Record each result using native application scoring logic.
    for number, row in enumerate(DATA, start=1):
        rnd, court, a1, a2, b1, b2, sa, sb = row

        with database.connect() as db:
            match = db.execute("""
                SELECT match_id FROM matches
                WHERE tournament_id = ? AND match_number = ?
            """, (tournament_id, number)).fetchone()

        if not match:
            raise RuntimeError(f"Match {number} missing.")

        result = database.record_score(
            group_id=GROUP_ID,
            score_a=sa,
            score_b=sb,
            submitted_by=None,
            code=code,
            match_id=match["match_id"],
        )

        print(
            f"Round {rnd} | Court {court} | Match {number}: "
            f"{a1}/{a2} {sa}-{sb} {b1}/{b2} "
            f"| {'COMPLETED' if result['completed'] else 'Recorded'}"
        )

    # Final database verification.
    with database.connect() as db:
        tournament = db.execute("""
            SELECT * FROM tournaments
            WHERE tournament_id = ?
        """, (tournament_id,)).fetchone()

        counts = db.execute("""
            SELECT
                COUNT(*) AS total,
                SUM(status = 'completed') AS completed,
                SUM(status = 'scheduled') AS pending
            FROM matches WHERE tournament_id = ?
        """, (tournament_id,)).fetchone()

        audits = db.execute("""
            SELECT COUNT(*) FROM score_audit sa
            JOIN matches m ON m.match_id = sa.match_id
            WHERE m.tournament_id = ?
        """, (tournament_id,)).fetchone()[0]

        bad = db.execute("""
            SELECT match_number, score_a, score_b
            FROM matches
            WHERE tournament_id = ?
            ORDER BY match_number
        """, (tournament_id,)).fetchall()

        if tournament["status"] != "completed":
            raise RuntimeError("Tournament was not completed.")

        if counts["total"] != 14 or counts["completed"] != 14:
            raise RuntimeError(f"Match verification failed: {dict(counts)}")

        if counts["pending"] != 0 or audits != 14:
            raise RuntimeError("Pending matches or audit count mismatch.")

        for i, match in enumerate(bad):
            expected = DATA[i][6:8]
            if (match["score_a"], match["score_b"]) != expected:
                raise RuntimeError(
                    f"Score mismatch in match {match['match_number']}"
                )

    print("\n" + "=" * 45)
    print("SUCCESS: TOURNAMENT CREATED AND COMPLETED")
    print("=" * 45)
    print(f"Tournament ID : {tournament_id}")
    print(f"Tournament code: {code}")
    print(f"Status        : {tournament['status']}")
    print(f"Matches       : {counts['completed']}/14")
    print(f"Score audits  : {audits}/14")
    print(f"Backup        : {backup}")
    print("\nUse this code in Telegram:")
    print(f"/leaderboard {code}")


if __name__ == "__main__":
    main()
