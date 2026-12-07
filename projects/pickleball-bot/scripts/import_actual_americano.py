import argparse
import secrets
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from database import (
    DB_PATH,
    connect,
    _validate_tournament_fixtures,
    record_score,
)

GROUP_ID = -5107679666
PLAYER_IDS = {
    "Bala": 1,
    "Eswar": 5,
    "Jawahar": 6,
    "Rassoul": 3,
    "Sakthi": 2,
}

# Team A, Team B, score A, score B
RESULTS = [
    (("Sakthi", "Rassoul"), ("Bala", "Jawahar"), 14, 15),
    (("Bala", "Rassoul"), ("Eswar", "Jawahar"), 15, 5),
    (("Bala", "Sakthi"), ("Rassoul", "Eswar"), 13, 15),
    (("Rassoul", "Jawahar"), ("Sakthi", "Eswar"), 15, 14),
    (("Sakthi", "Jawahar"), ("Bala", "Eswar"), 7, 15),
    (("Sakthi", "Rassoul"), ("Bala", "Jawahar"), 9, 15),
    (("Bala", "Rassoul"), ("Eswar", "Jawahar"), 15, 9),
    (("Bala", "Sakthi"), ("Rassoul", "Eswar"), 15, 7),
    (("Rassoul", "Jawahar"), ("Sakthi", "Eswar"), 14, 15),
    (("Sakthi", "Jawahar"), ("Bala", "Eswar"), 9, 15),
]

NAME_PREFIX = "Actual Americano Reconstruction"


def build_fixtures():
    fixtures = []
    for number, (team_a, team_b, _, _) in enumerate(RESULTS, 1):
        fixtures.append({
            "match_number": number,
            "round_number": number,
            "court_number": 1,
            "player_a1": PLAYER_IDS[team_a[0]],
            "player_a2": PLAYER_IDS[team_a[1]],
            "player_b1": PLAYER_IDS[team_b[0]],
            "player_b2": PLAYER_IDS[team_b[1]],
        })
    return fixtures


def check_database():
    with connect() as db:
        group = db.execute(
            "SELECT group_title FROM groups WHERE group_id=?",
            (GROUP_ID,),
        ).fetchone()
        if not group:
            raise RuntimeError("Expected group was not found.")

        rows = db.execute(
            "SELECT player_id, display_name FROM players WHERE group_id=?",
            (GROUP_ID,),
        ).fetchall()
        registered = {r["display_name"]: r["player_id"] for r in rows}

        for name, player_id in PLAYER_IDS.items():
            if registered.get(name) != player_id:
                raise RuntimeError(
                    f"Player mismatch for {name}: "
                    f"expected ID {player_id}, found {registered.get(name)}"
                )

        active = db.execute(
            "SELECT tournament_code FROM tournaments "
            "WHERE group_id=? AND status='active'",
            (GROUP_ID,),
        ).fetchall()
        if active:
            raise RuntimeError(
                "An active tournament exists: "
                + ", ".join(r["tournament_code"] for r in active)
            )

        existing = db.execute(
            "SELECT tournament_code FROM tournaments "
            "WHERE group_id=? AND tournament_name LIKE ?",
            (GROUP_ID, NAME_PREFIX + "%"),
        ).fetchone()
        if existing:
            raise RuntimeError(
                "This reconstruction already exists: "
                + existing["tournament_code"]
            )

    fixtures = build_fixtures()
    _validate_tournament_fixtures(
        list(PLAYER_IDS.values()), fixtures, 1, "americano_doubles"
    )
    return fixtures


def make_backup():
    backup_dir = Path("backups")
    backup_dir.mkdir(exist_ok=True)
    backup_path = backup_dir / (
        "pre-actual-import-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".db"
    )

    source = sqlite3.connect(str(DB_PATH))
    destination = sqlite3.connect(str(backup_path))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()

    return backup_path


def restore_backup(backup_path):
    source = sqlite3.connect(str(backup_path))
    destination = sqlite3.connect(str(DB_PATH))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()


def apply_import(fixtures):
    service = subprocess.run(
        ["systemctl", "is-active", "--quiet", "pickleball-bot.service"],
        check=False,
    )
    if service.returncode == 0:
        raise RuntimeError(
            "Bot service is running. Stop it before applying the import."
        )

    backup_path = make_backup()
    print(f"Database backup: {backup_path}")

    try:
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")

            active = db.execute(
                "SELECT 1 FROM tournaments "
                "WHERE group_id=? AND status='active'",
                (GROUP_ID,),
            ).fetchone()
            if active:
                raise RuntimeError("An active tournament appeared; aborting.")

            code = None
            for _ in range(20):
                candidate = (
                    "PB-" + datetime.now().strftime("%y%m%d")
                    + "-" + secrets.token_hex(2).upper()
                )
                exists = db.execute(
                    "SELECT 1 FROM tournaments "
                    "WHERE group_id=? AND tournament_code=?",
                    (GROUP_ID, candidate),
                ).fetchone()
                if not exists:
                    code = candidate
                    break

            if not code:
                raise RuntimeError("Could not allocate tournament code.")

            cursor = db.execute(
                """
                INSERT INTO tournaments (
                    group_id, tournament_code, tournament_name,
                    format, scoring_type, revenge_round, rest_fairness,
                    americano_schedule, points_target, court_count,
                    status, created_by
                )
                VALUES (?, ?, ?, 'americano_doubles', 'legacy',
                        1, 0, 'standard', 15, 1, 'active', NULL)
                """,
                (GROUP_ID, code, NAME_PREFIX + " " + code),
            )
            tournament_id = cursor.lastrowid

            db.executemany(
                "INSERT INTO tournament_players (tournament_id, player_id) "
                "VALUES (?, ?)",
                [(tournament_id, pid) for pid in PLAYER_IDS.values()],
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
                        f["round_number"],
                        f["court_number"],
                        f["player_a1"],
                        f["player_a2"],
                        f["player_b1"],
                        f["player_b2"],
                    )
                    for f in fixtures
                ],
            )

        # Use the application's normal scoring function for every result.
        with connect() as db:
            match_rows = db.execute(
                "SELECT match_id, match_number FROM matches "
                "WHERE tournament_id=? ORDER BY match_number",
                (tournament_id,),
            ).fetchall()

        for row, result in zip(match_rows, RESULTS):
            _, _, score_a, score_b = result
            record_score(
                GROUP_ID,
                score_a,
                score_b,
                submitted_by=None,
                code=code,
                match_id=row["match_id"],
            )
            print(
                f"Recorded match {row['match_number']}: "
                f"{score_a}-{score_b}"
            )

        with connect() as db:
            tournament = db.execute(
                "SELECT status, tournament_code FROM tournaments "
                "WHERE tournament_id=?",
                (tournament_id,),
            ).fetchone()
            matches = db.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) "
                "AS completed FROM matches WHERE tournament_id=?",
                (tournament_id,),
            ).fetchone()
            audits = db.execute(
                """
                SELECT COUNT(*) AS total FROM score_audit
                WHERE match_id IN (
                    SELECT match_id FROM matches WHERE tournament_id=?
                )
                """,
                (tournament_id,),
            ).fetchone()["total"]

        if (
            tournament["status"] != "completed"
            or matches["total"] != 10
            or matches["completed"] != 10
            or audits != 10
        ):
            raise RuntimeError(
                "Final verification failed. Restoring database backup."
            )

        print("\nIMPORT SUCCESSFUL")
        print("Tournament code:", tournament["tournament_code"])
        print("Status:", tournament["status"])
        print("Completed matches:", matches["completed"], "/", matches["total"])
        print("Score audit entries:", audits)
        print("Backup retained:", backup_path)

    except Exception:
        print("\nIMPORT FAILED. Restoring the pre-import database backup.")
        restore_backup(backup_path)
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply", action="store_true",
        help="Actually create the tournament and import its scores.",
    )
    args = parser.parse_args()

    fixtures = check_database()

    print("Group: The Groots")
    print("Players:", ", ".join(PLAYER_IDS))
    print("Format: Standard Americano")
    print("Courts: 1 | Target: 15 | Revenge: Yes")
    print("\nPlanned historical results:")

    for number, (team_a, team_b, score_a, score_b) in enumerate(RESULTS, 1):
        leg = "REVENGE" if number > 5 else "ORIGINAL"
        print(
            f"{number:02d} [{leg}] "
            f"{' & '.join(team_a)} {score_a}-{score_b} "
            f"{' & '.join(team_b)}"
        )

    print("\nFixture validation: PASSED")

    if not args.apply:
        print("\nDRY RUN ONLY. No database changes made.")
        print("If this plan is correct, stop the bot and run with --apply.")
        return

    apply_import(fixtures)


if __name__ == "__main__":
    main()
