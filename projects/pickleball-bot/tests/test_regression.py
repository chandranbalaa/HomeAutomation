import sqlite3
from collections import Counter
from itertools import combinations
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import database
import reports
import scheduler


class TournamentRegressionTests(unittest.TestCase):

    def setUp(self):
        self.original_db_path = database.DB_PATH
        self.temp_dir = tempfile.TemporaryDirectory(prefix="pb-rc-test-")
        database.DB_PATH = Path(self.temp_dir.name) / "test.db"
        database.initialize()

        self.group_id = -100123456
        database.register_group(self.group_id, "Regression Test Group")
        self.players = [
            database.add_player(self.group_id, name)[0]["player_id"]
            for name in ("Alpha", "Bravo", "Charlie", "Delta")
        ]

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def create(self, fmt, count=4, **kwargs):
        return database.create_tournament(
            group_id=self.group_id,
            player_ids=self.players[:count],
            tournament_format=fmt,
            **kwargs,
        )

    def first_match_id(self, tournament_id):
        with database.connect() as db:
            row = db.execute(
                "SELECT match_id FROM matches WHERE tournament_id = ? "
                "ORDER BY match_number LIMIT 1",
                (tournament_id,),
            ).fetchone()
        return row["match_id"]

    def score(self, tournament, a, b):
        return database.record_score(
            self.group_id, a, b,
            submitted_by=12345,
            code=tournament["code"],
            match_id=self.first_match_id(tournament["tournament_id"]),
        )


    def test_bulk_forfeit_records_all_pending_matches_atomically(self):
        tournament = self.create(
            "singles", count=4, scoring_type="rally_point"
        )

        with database.connect() as db:
            matches = db.execute(
                "SELECT match_number FROM matches "
                "WHERE tournament_id = ? ORDER BY match_number",
                (tournament["tournament_id"],),
            ).fetchall()

        selections = {
            row["match_number"]: (
                "A" if row["match_number"] % 2 else "B"
            )
            for row in matches
        }

        result = database.forfeit_remaining_matches(
            self.group_id,
            tournament["code"],
            selections,
            submitted_by=12345,
            reason="Remaining matches forfeited",
        )

        self.assertEqual(result["forfeited_count"], len(matches))
        self.assertTrue(result["completed"])

        with database.connect() as db:
            statuses = db.execute(
                "SELECT status FROM matches WHERE tournament_id = ?",
                (tournament["tournament_id"],),
            ).fetchall()
            audit_count = db.execute(
                "SELECT COUNT(*) FROM match_forfeit_audit a "
                "JOIN matches m ON m.match_id = a.match_id "
                "WHERE m.tournament_id = ? AND a.action = 'recorded'",
                (tournament["tournament_id"],),
            ).fetchone()[0]

        self.assertTrue(all(row["status"] == "forfeited" for row in statuses))
        self.assertEqual(audit_count, len(matches))

    def test_bulk_forfeit_rejects_incomplete_selection_without_changes(self):
        tournament = self.create(
            "singles", count=4, scoring_type="rally_point"
        )

        with database.connect() as db:
            match = db.execute(
                "SELECT match_number FROM matches "
                "WHERE tournament_id = ? ORDER BY match_number LIMIT 1",
                (tournament["tournament_id"],),
            ).fetchone()

        with self.assertRaises(ValueError):
            database.forfeit_remaining_matches(
                self.group_id,
                tournament["code"],
                {match["match_number"]: "A"},
                submitted_by=12345,
            )

        with database.connect() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM matches "
                "WHERE tournament_id = ? AND status = 'forfeited'",
                (tournament["tournament_id"],),
            ).fetchone()[0]

        self.assertEqual(count, 0)

    def test_singles_forfeit_counts_result_without_scores_and_reverses(self):
        tournament = self.create("singles", count=2, scoring_type="rally_point")
        match_id = self.first_match_id(tournament["tournament_id"])

        with database.connect() as db:
            match = db.execute(
                "SELECT * FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()

        result = database.record_forfeit(
            self.group_id, tournament["code"], match["match_number"],
            "B", submitted_by=12345, reason="Player unavailable",
        )

        self.assertTrue(result["completed"])

        leaderboard = {
            item["player"]: item
            for item in database.get_leaderboard(
                self.group_id, tournament["code"]
            )
        }
        winner = leaderboard["Alpha"]
        loser = leaderboard["Bravo"]

        self.assertEqual((winner["mp"], winner["w"], winner["l"]), (1, 1, 0))
        self.assertEqual((loser["mp"], loser["w"], loser["l"]), (1, 0, 1))

        for item in leaderboard.values():
            self.assertEqual(item["pf"], 0)
            self.assertEqual(item["pa"], 0)
            self.assertEqual(item["gd"], 0)

        with database.connect() as db:
            saved = db.execute(
                "SELECT * FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()
            self.assertEqual(saved["status"], "forfeited")
            self.assertIsNone(saved["score_a"])
            self.assertIsNone(saved["score_b"])
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM score_audit WHERE match_id = ?",
                    (match_id,),
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM match_forfeit_audit WHERE match_id = ?",
                    (match_id,),
                ).fetchone()[0],
                1,
            )

        tournament_row = database.get_tournament(
            self.group_id, tournament["code"]
        )
        self.assertEqual(tournament_row["status"], "completed")

        database.reverse_forfeit(
            self.group_id, tournament["code"], match["match_number"],
            submitted_by=12345,
        )

        tournament_row = database.get_tournament(
            self.group_id, tournament["code"]
        )
        self.assertEqual(tournament_row["status"], "active")

        with database.connect() as db:
            saved = db.execute(
                "SELECT status FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()
            self.assertEqual(saved["status"], "scheduled")
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM match_forfeits WHERE match_id = ?",
                    (match_id,),
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM match_forfeit_audit WHERE match_id = ?",
                    (match_id,),
                ).fetchone()[0],
                2,
            )

        leaderboard = database.get_leaderboard(
            self.group_id, tournament["code"]
        )
        self.assertTrue(all(item["mp"] == 0 for item in leaderboard))

    def test_fixed_doubles_forfeit_counts_both_team_members_without_points(self):
        tournament = self.create("fixed_doubles", count=4, scoring_type="rally_point")
        match_id = self.first_match_id(tournament["tournament_id"])

        with database.connect() as db:
            match = db.execute(
                "SELECT * FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()

        database.record_forfeit(
            self.group_id, tournament["code"], match["match_number"],
            "A", submitted_by=12345,
        )

        leaderboard = database.get_leaderboard(
            self.group_id, tournament["code"]
        )
        team_a = tuple(sorted((match["player_a1"], match["player_a2"])))
        team_b = tuple(sorted((match["player_b1"], match["player_b2"])))
        entries = {item["members"]: item for item in leaderboard}

        self.assertEqual((entries[team_a]["mp"], entries[team_a]["w"],
                          entries[team_a]["l"]), (1, 0, 1))
        self.assertEqual((entries[team_b]["mp"], entries[team_b]["w"],
                          entries[team_b]["l"]), (1, 1, 0))

        for team in (team_a, team_b):
            self.assertEqual(entries[team]["pf"], 0)
            self.assertEqual(entries[team]["pa"], 0)
            self.assertEqual(entries[team]["gd"], 0)

    def test_americano_forfeit_counts_both_players_without_points(self):
        tournament = self.create("americano_doubles", count=4)
        match_id = self.first_match_id(tournament["tournament_id"])

        with database.connect() as db:
            match = db.execute(
                "SELECT * FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()

        database.record_forfeit(
            self.group_id, tournament["code"], match["match_number"],
            "B", submitted_by=12345,
        )

        leaderboard = {
            item["player"]: item
            for item in database.get_leaderboard(
                self.group_id, tournament["code"]
            )
        }

        for player_id in (match["player_a1"], match["player_a2"]):
            name = next(
                p["display_name"] for p in database.list_players(self.group_id)
                if p["player_id"] == player_id
            )
            self.assertEqual(leaderboard[name]["mp"], 1)
            self.assertEqual(leaderboard[name]["w"], 1)
            self.assertEqual(leaderboard[name]["l"], 0)

        for player_id in (match["player_b1"], match["player_b2"]):
            name = next(
                p["display_name"] for p in database.list_players(self.group_id)
                if p["player_id"] == player_id
            )
            self.assertEqual(leaderboard[name]["mp"], 1)
            self.assertEqual(leaderboard[name]["w"], 0)
            self.assertEqual(leaderboard[name]["l"], 1)

        for item in leaderboard.values():
            self.assertEqual(item["pf"], 0)
            self.assertEqual(item["pa"], 0)
            self.assertEqual(item["gd"], 0)

    def test_create_tournament_rejects_invalid_fixtures_before_database_access(self):
        invalid_fixture = {
            "match_number": 1,
            "round_number": 1,
            "court_number": 1,
            "player_a1": self.players[0],
            "player_a2": self.players[1],
            "player_b1": self.players[1],
            "player_b2": self.players[1],
        }

        with database.connect() as db:
            tournaments_before = db.execute(
                "SELECT COUNT(*) FROM tournaments"
            ).fetchone()[0]
            matches_before = db.execute(
                "SELECT COUNT(*) FROM matches"
            ).fetchone()[0]

        with patch(
            "scheduler.generate_singles_fixtures",
            return_value=[invalid_fixture],
        ):
            with patch(
                "database.connect",
                side_effect=AssertionError(
                    "Database must not be accessed for invalid fixtures."
                ),
            ):
                with self.assertRaisesRegex(ValueError, "Singles match"):
                    database.create_tournament(
                        group_id=self.group_id,
                        player_ids=self.players[:2],
                        tournament_format="singles",
                        scoring_type="rally_point",
                        court_count=1,
                    )

        with database.connect() as db:
            tournaments_after = db.execute(
                "SELECT COUNT(*) FROM tournaments"
            ).fetchone()[0]
            matches_after = db.execute(
                "SELECT COUNT(*) FROM matches"
            ).fetchone()[0]

        self.assertEqual(tournaments_after, tournaments_before)
        self.assertEqual(matches_after, matches_before)

    def test_inactive_player_history_is_available_when_requested(self):
        tournament = self.create(
            "singles", count=2, scoring_type="rally_point"
        )
        self.score(tournament, 15, 10)

        inactive_id = self.players[0]
        with database.connect() as db:
            db.execute(
                "UPDATE players SET is_active = 0 WHERE player_id = ?",
                (inactive_id,),
            )

        normal_stats = reports.get_career_stats(self.group_id)
        full_stats = reports.get_career_stats(
            self.group_id, include_inactive=True
        )

        self.assertNotIn(
            "Alpha", [entry["player"] for entry in normal_stats]
        )
        alpha = next(
            entry for entry in full_stats if entry["player"] == "Alpha"
        )
        self.assertEqual(alpha["mp"], 1)
        self.assertEqual(alpha["w"], 1)

    def test_database_connection_closes_after_context(self):
        with database.connect() as db:
            db.execute("SELECT 1")

        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")

    def test_database_integrity_and_foreign_keys(self):
        with database.connect() as db:
            self.assertEqual(
                db.execute("PRAGMA integrity_check").fetchone()[0], "ok"
            )
            self.assertEqual(
                db.execute("PRAGMA foreign_key_check").fetchall(), []
            )

    def test_player_registration_and_reactivation(self):
        player, created = database.add_player(self.group_id, "Echo")
        self.assertTrue(created)

        removed = database.remove_player(self.group_id, "Echo")
        self.assertEqual(removed["player_id"], player["player_id"])

        restored, reactivated = database.add_player(self.group_id, "Echo")
        self.assertTrue(reactivated)
        self.assertEqual(restored["player_id"], player["player_id"])

        active = database.list_players(self.group_id)
        self.assertIn(player["player_id"], [p["player_id"] for p in active])

    def test_singles_requires_win_by_two(self):
        tournament = self.create(
            "singles", count=2, scoring_type="service_point"
        )

        with self.assertRaises(ValueError):
            self.score(tournament, 15, 14)

        result = self.score(tournament, 16, 14)
        self.assertTrue(result["completed"])

    def test_singles_rally_point_uses_same_official_score_rule(self):
        tournament = self.create(
            "singles", count=2, scoring_type="rally_point"
        )

        result = self.score(tournament, 15, 10)
        self.assertTrue(result["completed"])

    def test_fixed_doubles_requires_win_by_two(self):
        tournament = self.create(
            "fixed_doubles", count=4, scoring_type="service_point"
        )

        with self.assertRaises(ValueError):
            self.score(tournament, 15, 14)

        result = self.score(tournament, 16, 14)
        self.assertTrue(result["completed"])


    def test_americano_schedule_matrix_all_rosters_modes_and_courts(self):
        standard_counts = {
            4: (3, 3), 5: (5, 4), 6: (9, 6),
            7: (14, 8), 8: (14, 7), 9: (18, 8),
        }

        for n in range(4, 17):
            player_ids = list(self.players)
            while len(player_ids) < n:
                name = f"MatrixPlayer{len(player_ids) + 1}"
                player_ids.append(
                    database.add_player(self.group_id, name)[0]["player_id"]
                )

            for mode in ("standard", "all_combinations"):
                for courts in range(1, 5):
                    with self.subTest(
                        players=n, mode=mode, courts=courts
                    ):
                        fixtures = scheduler.generate_fixtures(
                            player_ids, court_count=courts,
                            americano_schedule=mode,
                        )

                        if mode == "standard":
                            if n <= 9:
                                expected_count, target = standard_counts[n]
                            else:
                                expected_count, target = n * 2, 8
                            self.assertEqual(len(fixtures), expected_count)
                        else:
                            self.assertEqual(
                                len(fixtures), (n * (n - 1) + 3) // 4
                            )
                            target = None

                        appearances = Counter({p: 0 for p in player_ids})
                        partnerships = set()
                        rounds = {}

                        for fixture in fixtures:
                            ids = [
                                fixture["player_a1"],
                                fixture["player_a2"],
                                fixture["player_b1"],
                                fixture["player_b2"],
                            ]
                            self.assertEqual(len(set(ids)), 4)
                            self.assertTrue(set(ids).issubset(player_ids))

                            for player in ids:
                                appearances[player] += 1

                            partnerships.add(tuple(sorted(ids[:2])))
                            partnerships.add(tuple(sorted(ids[2:])))

                            round_no = fixture["round_number"]
                            rounds.setdefault(round_no, []).append(fixture)

                        if mode == "all_combinations" or n <= 9:
                            self.assertEqual(
                                partnerships, set(combinations(player_ids, 2))
                            )

                        values = list(appearances.values())
                        if target is not None:
                            self.assertEqual(set(values), {target})
                        else:
                            self.assertLessEqual(max(values) - min(values), 1)

                        for round_fixtures in rounds.values():
                            self.assertLessEqual(len(round_fixtures), courts)
                            used = set()
                            court_numbers = set()
                            for fixture in round_fixtures:
                                ids = {
                                    fixture["player_a1"],
                                    fixture["player_a2"],
                                    fixture["player_b1"],
                                    fixture["player_b2"],
                                }
                                self.assertFalse(used & ids)
                                used.update(ids)
                                court_numbers.add(fixture["court_number"])
                            self.assertEqual(
                                len(court_numbers), len(round_fixtures)
                            )

    def test_small_standard_americano_randomized_generation_stability(self):
        expected = {5: (5, 4), 6: (9, 6), 7: (14, 8), 9: (18, 8)}

        for n, (match_count, target) in expected.items():
            player_ids = list(self.players)
            while len(player_ids) < n:
                name = f"RandomPlayer{len(player_ids) + 1}"
                player_ids.append(
                    database.add_player(self.group_id, name)[0]["player_id"]
                )

            for attempt in range(20):
                with self.subTest(players=n, attempt=attempt):
                    fixtures = scheduler.generate_fixtures(
                        player_ids, court_count=1,
                        americano_schedule="standard",
                    )
                    self.assertEqual(len(fixtures), match_count)
                    counts = Counter(
                        p for f in fixtures for p in (
                            f["player_a1"], f["player_a2"],
                            f["player_b1"], f["player_b2"],
                        )
                    )
                    self.assertEqual(set(counts.values()), {target})

    def test_six_player_standard_americano_revenge_is_exact_and_balanced(self):
        player_ids = list(self.players)
        for name in ("Echo", "Foxtrot"):
            player_ids.append(
                database.add_player(self.group_id, name)[0]["player_id"]
            )

        tournament = database.create_tournament(
            group_id=self.group_id,
            player_ids=player_ids,
            tournament_format="americano_doubles",
            revenge_round=True,
            court_count=1,
            americano_schedule="standard",
        )

        fixtures = tournament["fixtures"]
        self.assertEqual(len(fixtures), 18)

        original = fixtures[:9]
        revenge = fixtures[9:]
        round_offset = max(f["round_number"] for f in original)
        fields = (
            "player_a1", "player_a2", "player_b1", "player_b2"
        )

        for first, second in zip(original, revenge):
            for field in fields:
                self.assertEqual(first[field], second[field])
            self.assertEqual(
                second["match_number"], first["match_number"] + 9
            )
            self.assertEqual(
                second["round_number"],
                first["round_number"] + round_offset,
            )
            self.assertEqual(
                second["court_number"], first["court_number"]
            )

        counts = Counter(
            f[field]
            for f in fixtures
            for field in fields
        )
        self.assertEqual(set(counts.values()), {12})

    def test_americano_revenge_round_replays_exact_fixtures(self):
        tournament = self.create(
            "americano_doubles",
            count=4,
            revenge_round=True,
            court_count=2,
        )

        fixtures = tournament["fixtures"]

        self.assertTrue(tournament["revenge_round"])
        self.assertEqual(len(fixtures), 6)

        original = fixtures[:3]
        revenge = fixtures[3:]
        original_round_count = max(
            fixture["round_number"] for fixture in original
        )

        player_fields = (
            "player_a1",
            "player_a2",
            "player_b1",
            "player_b2",
        )

        for first, second in zip(original, revenge):
            for field in player_fields:
                self.assertEqual(first[field], second[field])

            self.assertEqual(
                second["match_number"],
                first["match_number"] + len(original),
            )
            self.assertEqual(
                second["round_number"],
                first["round_number"] + original_round_count,
            )
            self.assertEqual(
                second["court_number"],
                first["court_number"],
            )

    def test_americano_preserves_exact_target_rule(self):
        tournament = self.create(
            "americano_doubles", count=4, points_target=11
        )

        with self.assertRaises(ValueError):
            self.score(tournament, 12, 10)

        result = self.score(tournament, 11, 9)
        self.assertEqual(result["match"]["score_a"], 11)
        self.assertEqual(result["match"]["score_b"], 9)
        self.assertFalse(result["completed"])

    def test_invalid_scores_are_rejected(self):
        tournament = self.create(
            "singles", count=2, scoring_type="rally_point"
        )

        for a, b in ((-1, 15), (15, -1), (15, 15), (14, 12)):
            with self.subTest(score=(a, b)):
                with self.assertRaises(ValueError):
                    self.score(tournament, a, b)

    def test_completed_match_cannot_be_scored_twice(self):
        tournament = self.create(
            "singles", count=2, scoring_type="rally_point"
        )
        match_id = self.first_match_id(tournament["tournament_id"])

        database.record_score(
            self.group_id, 15, 10,
            code=tournament["code"], match_id=match_id
        )

        with self.assertRaises(ValueError):
            database.record_score(
                self.group_id, 15, 10,
                code=tournament["code"], match_id=match_id
            )

    def test_delete_tournament_removes_owned_data_and_preserves_shared_data(self):
        target = self.create("singles", count=4, scoring_type="rally_point")
        unrelated = self.create("singles", count=2, scoring_type="rally_point")
        target_match = self.first_match_id(target["tournament_id"])
        unrelated_match = self.first_match_id(unrelated["tournament_id"])

        database.record_score(
            self.group_id, 15, 10, code=target["code"],
            match_id=target_match, submitted_by=12345,
        )
        with database.connect() as db:
            db.execute(
                "INSERT INTO match_announcements (chat_id, message_id, match_id) "
                "VALUES (?, ?, ?)",
                (self.group_id, 987654, target_match),
            )

        result = database.delete_tournament(self.group_id, target["code"])
        self.assertEqual(result["matches"], target["match_count"])
        self.assertEqual(result["score_audit"], 1)
        self.assertEqual(result["announcements"], 1)
        self.assertEqual(result["registrations"], 4)

        with database.connect() as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM tournaments WHERE tournament_id = ?",
                (target["tournament_id"],),
            ).fetchone())
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM matches WHERE tournament_id = ?",
                (target["tournament_id"],),
            ).fetchone()[0], 0)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM tournament_players WHERE tournament_id = ?",
                (target["tournament_id"],),
            ).fetchone()[0], 0)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM score_audit WHERE match_id = ?",
                (target_match,),
            ).fetchone()[0], 0)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM match_announcements WHERE match_id = ?",
                (target_match,),
            ).fetchone()[0], 0)
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM tournaments WHERE tournament_id = ?",
                (unrelated["tournament_id"],),
            ).fetchone())
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM matches WHERE match_id = ?",
                (unrelated_match,),
            ).fetchone())
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM players WHERE group_id = ?",
                (self.group_id,),
            ).fetchone()[0], 4)
            self.assertEqual(
                db.execute("PRAGMA foreign_key_check").fetchall(), []
            )

    def test_completed_tournament_requires_simulation_before_deletion(self):
        tournament = self.create("singles", count=4, scoring_type="rally_point")

        with database.connect() as db:
            db.execute(
                "UPDATE tournaments SET status = 'completed' "
                "WHERE tournament_id = ?",
                (tournament["tournament_id"],),
            )

        with self.assertRaisesRegex(ValueError, "protected"):
            database.delete_tournament(self.group_id, tournament["code"])

        self.assertTrue(database.set_tournament_simulation(
            self.group_id, tournament["code"]
        ))

        result = database.delete_tournament(self.group_id, tournament["code"])
        self.assertEqual(result["tournament_code"], tournament["code"])

    def test_abandoned_tournament_preserves_played_result_without_champion(self):
        tournament = self.create("singles", count=4, scoring_type="rally_point")

        self.score(tournament, 15, 10)

        result = database.abandon_remaining_matches(
            self.group_id,
            tournament["code"],
            submitted_by=12345,
            reason="Regression test",
        )
        self.assertTrue(result["abandoned"])
        self.assertFalse(result["completed"])

        with database.connect() as db:
            row = db.execute(
                "SELECT status FROM tournaments WHERE tournament_id = ?",
                (tournament["tournament_id"],),
            ).fetchone()
            statuses = db.execute(
                "SELECT status, COUNT(*) AS count FROM matches "
                "WHERE tournament_id = ? GROUP BY status",
                (tournament["tournament_id"],),
            ).fetchall()

        self.assertEqual(row["status"], "abandoned")
        counts = {item["status"]: item["count"] for item in statuses}
        self.assertEqual(counts.get("completed", 0), 1)
        self.assertGreater(counts.get("abandoned", 0), 0)

        # Played results count in career stats even when the tournament
        # is abandoned. Abandoned fixtures do not count as matches.
        with database.connect() as db:
            played_match = db.execute(
                "SELECT player_a1, player_b1, score_a, score_b "
                "FROM matches WHERE match_id = ?",
                (self.first_match_id(tournament["tournament_id"]),),
            ).fetchone()

        career = {
            entry["player_id"]: entry
            for entry in reports.get_career_stats(self.group_id)
        }

        player_a = career[played_match["player_a1"]]
        player_b = career[played_match["player_b1"]]
        score_a = played_match["score_a"]
        score_b = played_match["score_b"]

        self.assertEqual(
            (player_a["mp"], player_a["w"], player_a["l"],
             player_a["pf"], player_a["pa"]),
            (1, int(score_a > score_b), int(score_a < score_b),
             score_a, score_b),
        )
        self.assertEqual(
            (player_b["mp"], player_b["w"], player_b["l"],
             player_b["pf"], player_b["pa"]),
            (1, int(score_b > score_a), int(score_b < score_a),
             score_b, score_a),
        )

        # Only the two players in the played fixture count; abandoned
        # fixtures do not create career matches.
        self.assertEqual(sum(entry["mp"] for entry in career.values()), 2)

        # Abandoned tournaments must not contribute titles or
        # completed-tournament participation.
        tournament_records = reports.get_tournament_records(self.group_id)
        for player_id in self.players:
            self.assertNotIn(player_id, tournament_records)

        summary = reports.build_tournament_summary(
            self.group_id, tournament["code"]
        )
        self.assertIn("no champion or runner-up declared", summary.lower())

        with self.assertRaisesRegex(ValueError, "protected"):
            database.delete_tournament(self.group_id, tournament["code"])

        database.set_tournament_simulation(
            self.group_id, tournament["code"], True
        )
        deleted = database.delete_tournament(
            self.group_id, tournament["code"]
        )
        self.assertEqual(deleted["tournament_code"], tournament["code"])

    def test_simulation_flag_defaults_to_zero(self):
        tournament = self.create("singles", count=2, scoring_type="rally_point")

        with database.connect() as db:
            row = db.execute(
                "SELECT is_simulation FROM tournaments WHERE tournament_id = ?",
                (tournament["tournament_id"],),
            ).fetchone()

        self.assertEqual(row["is_simulation"], 0)

    def test_delete_tournament_rejects_wrong_group_or_unknown_code(self):
        tournament = self.create(
            "singles", count=2, scoring_type="rally_point"
        )
        with self.assertRaises(ValueError):
            database.delete_tournament(self.group_id - 1, tournament["code"])
        with self.assertRaises(ValueError):
            database.delete_tournament(self.group_id, "NOT-A-REAL-CODE")
        with database.connect() as db:
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM tournaments WHERE tournament_id = ?",
                (tournament["tournament_id"],),
            ).fetchone())

    def test_singles_revenge_round_fixture_count(self):
        tournament = self.create(
            "singles", count=3,
            scoring_type="rally_point",
            revenge_round=True,
        )
        self.assertEqual(tournament["match_count"], 6)

    def test_fixed_doubles_revenge_round_fixture_count(self):
        tournament = self.create(
            "fixed_doubles", count=4,
            scoring_type="rally_point",
            revenge_round=True,
        )
        self.assertEqual(tournament["match_count"], 2)

    def test_career_stats_count_singles_player_once(self):
        tournament = self.create(
            "singles", count=2, scoring_type="rally_point"
        )
        self.score(tournament, 15, 10)

        stats = reports.get_career_stats(self.group_id)
        played = {
            entry["player"]: entry["mp"]
            for entry in stats
        }

        self.assertEqual(played["Alpha"], 1)
        self.assertEqual(played["Bravo"], 1)
        self.assertEqual(played["Charlie"], 0)
        self.assertEqual(played["Delta"], 0)

    def test_zero_match_players_remain_in_career_stats(self):
        stats = reports.get_career_stats(self.group_id)
        self.assertEqual(len(stats), 4)
        self.assertTrue(all(entry["mp"] == 0 for entry in stats))

    def test_all_format_partnership_stats_aggregate_sort_and_exclude_simulations(self):
        americano = self.create("americano_doubles", count=4)
        fixed = self.create("fixed_doubles", count=4, scoring_type="rally_point")
        simulated = self.create("americano_doubles", count=4)
        alpha, bravo, charlie, delta = self.players

        with database.connect() as db:
            def match_ids(tournament):
                return [
                    row["match_id"] for row in db.execute(
                        "SELECT match_id FROM matches WHERE tournament_id = ? "
                        "ORDER BY match_number LIMIT 3",
                        (tournament["tournament_id"],),
                    ).fetchall()
                ]

            a_ids = match_ids(americano)
            f_ids = match_ids(fixed)
            sim_id = match_ids(simulated)[0]

            fixtures = [
                # Americano: Alpha + Bravo, side A, win by 7.
                (a_ids[0], alpha, bravo, charlie, delta, 15, 8),
                # Americano: Alpha + Charlie, side B, win by 6.
                (a_ids[1], bravo, delta, alpha, charlie, 9, 15),
                # Fixed Doubles: Alpha + Delta, side A, win by 10.
                (f_ids[0], alpha, delta, bravo, charlie, 15, 5),
                # Fixed Doubles: Alpha + Bravo, side B, loss by 4.
                (a_ids[2], delta, charlie, alpha, bravo, 15, 11),
                # This simulated result must not be counted.
                (sim_id, alpha, charlie, bravo, delta, 99, 1),
            ]

            for mid, a1, a2, b1, b2, sa, sb in fixtures:
                db.execute("""
                    UPDATE matches
                    SET player_a1 = ?, player_a2 = ?,
                        player_b1 = ?, player_b2 = ?,
                        score_a = ?, score_b = ?, status = 'completed'
                    WHERE match_id = ?
                """, (a1, a2, b1, b2, sa, sb, mid))

            db.execute(
                "UPDATE tournaments SET status = 'completed' "
                "WHERE tournament_id IN (?, ?)",
                (americano["tournament_id"], fixed["tournament_id"]),
            )
            db.execute(
                "UPDATE tournaments SET status = 'completed' "
                "WHERE tournament_id = ?",
                (simulated["tournament_id"],),
            )

        self.assertTrue(database.set_tournament_simulation(
            self.group_id, simulated["code"], True
        ))

        stats = reports.get_player_partnership_stats(self.group_id, alpha)
        self.assertEqual(
            [x["partner"] for x in stats],
            ["Delta", "Charlie", "Bravo"],
        )
        by_name = {x["partner"]: x for x in stats}

        self.assertEqual(
            {k: by_name["Delta"][k] for k in ("mp", "w", "l", "pf", "pa", "gd")},
            {"mp": 1, "w": 1, "l": 0, "pf": 15, "pa": 5, "gd": 10},
        )
        self.assertEqual(
            {k: by_name["Charlie"][k] for k in ("mp", "w", "l", "pf", "pa", "gd")},
            {"mp": 1, "w": 1, "l": 0, "pf": 15, "pa": 9, "gd": 6},
        )
        self.assertEqual(
            {k: by_name["Bravo"][k] for k in ("mp", "w", "l", "pf", "pa", "gd")},
            {"mp": 2, "w": 1, "l": 1, "pf": 26, "pa": 23, "gd": 3},
        )

    def test_americano_partner_stats_aggregate_both_sides_and_sort_correctly(self):
        tournament = self.create("americano_doubles", count=4)
        tournament_2 = self.create("americano_doubles", count=4)
        alpha, bravo, charlie, delta = self.players

        with database.connect() as db:
            match_ids = [
                row["match_id"]
                for row in db.execute(
                    "SELECT match_id FROM matches "
                    "WHERE tournament_id IN (?, ?) "
                    "ORDER BY match_id LIMIT 4",
                    (tournament["tournament_id"], tournament_2["tournament_id"]),
                ).fetchall()
            ]
            self.assertEqual(len(match_ids), 4)

            fixtures = [
                # Alpha + Bravo: one win and one loss.
                (alpha, bravo, charlie, delta, 11, 8),
                (alpha, bravo, charlie, delta, 9, 11),
                # Alpha + Charlie: Alpha is on side B.
                (bravo, delta, alpha, charlie, 5, 11),
                # Alpha + Delta: Alpha is on side A.
                (alpha, delta, bravo, charlie, 11, 4),
            ]

            for match_id, fixture in zip(match_ids, fixtures):
                a1, a2, b1, b2, score_a, score_b = fixture
                db.execute("""
                    UPDATE matches
                    SET player_a1 = ?, player_a2 = ?,
                        player_b1 = ?, player_b2 = ?,
                        score_a = ?, score_b = ?, status = 'completed'
                    WHERE match_id = ?
                """, (a1, a2, b1, b2, score_a, score_b, match_id))

            db.execute(
                "UPDATE tournaments SET status = 'completed' "
                "WHERE tournament_id IN (?, ?)",
                (tournament["tournament_id"], tournament_2["tournament_id"]),
            )

        stats = reports.get_americano_partner_stats(self.group_id, alpha)

        self.assertEqual(
            [item["partner"] for item in stats],
            ["Bravo", "Delta", "Charlie"],
        )

        bravo_stats = stats[0]
        self.assertEqual(
            {key: bravo_stats[key] for key in ("mp", "w", "l", "pf", "pa", "gd")},
            {"mp": 2, "w": 1, "l": 1, "pf": 20, "pa": 19, "gd": 1},
        )
        self.assertEqual(bravo_stats["win_pct"], 50.0)

        delta_stats = stats[1]
        self.assertEqual(
            {key: delta_stats[key] for key in ("mp", "w", "l", "pf", "pa", "gd")},
            {"mp": 1, "w": 1, "l": 0, "pf": 11, "pa": 4, "gd": 7},
        )

        charlie_stats = stats[2]
        self.assertEqual(
            {key: charlie_stats[key] for key in ("mp", "w", "l", "pf", "pa", "gd")},
            {"mp": 1, "w": 1, "l": 0, "pf": 11, "pa": 5, "gd": 6},
        )

    def test_americano_partner_stats_exclude_other_formats_and_uncompleted_tournaments(self):
        americano = self.create("americano_doubles", count=4)
        singles = self.create("singles", count=2, scoring_type="rally_point")

        with database.connect() as db:
            americano_match = db.execute(
                "SELECT match_id FROM matches WHERE tournament_id = ? "
                "ORDER BY match_number LIMIT 1",
                (americano["tournament_id"],),
            ).fetchone()["match_id"]
            singles_match = db.execute(
                "SELECT match_id FROM matches WHERE tournament_id = ? "
                "ORDER BY match_number LIMIT 1",
                (singles["tournament_id"],),
            ).fetchone()["match_id"]

            db.execute(
                "UPDATE matches SET status = 'completed', score_a = 11, score_b = 5 "
                "WHERE match_id = ?",
                (americano_match,),
            )
            # The Americano tournament deliberately remains in setup status.
            db.execute(
                "UPDATE tournaments SET status = 'completed' "
                "WHERE tournament_id = ?",
                (singles["tournament_id"],),
            )
            db.execute(
                "UPDATE matches SET status = 'completed', score_a = 15, score_b = 8 "
                "WHERE match_id = ?",
                (singles_match,),
            )

        self.assertEqual(
            reports.get_americano_partner_stats(self.group_id, self.players[0]),
            [],
        )

    def test_americano_partner_and_opponent_stats_include_played_matches_from_abandoned_tournaments(self):
        tournament = self.create("americano_doubles", count=4)
        alpha, bravo, charlie, delta = self.players

        with database.connect() as db:
            match_ids = [
                row["match_id"]
                for row in db.execute(
                    "SELECT match_id FROM matches WHERE tournament_id = ? "
                    "ORDER BY match_number LIMIT 2",
                    (tournament["tournament_id"],),
                ).fetchall()
            ]
            self.assertEqual(len(match_ids), 2)

            # One genuinely played match.
            db.execute("""
                UPDATE matches
                SET player_a1 = ?, player_a2 = ?,
                    player_b1 = ?, player_b2 = ?,
                    score_a = 11, score_b = 5, status = 'completed'
                WHERE match_id = ?
            """, (alpha, bravo, charlie, delta, match_ids[0]))

            # An unplayed fixture from the same abandoned tournament.
            db.execute("""
                UPDATE matches
                SET player_a1 = ?, player_a2 = ?,
                    player_b1 = ?, player_b2 = ?,
                    score_a = NULL, score_b = NULL, status = 'abandoned'
                WHERE match_id = ?
            """, (alpha, charlie, bravo, delta, match_ids[1]))

            db.execute(
                "UPDATE tournaments SET status = 'abandoned' "
                "WHERE tournament_id = ?",
                (tournament["tournament_id"],),
            )

        partner_stats = reports.get_americano_partner_stats(
            self.group_id, alpha
        )
        self.assertEqual(len(partner_stats), 1)
        self.assertEqual(partner_stats[0]["partner"], "Bravo")
        self.assertEqual(
            {key: partner_stats[0][key] for key in ("mp", "w", "l", "pf", "pa", "gd")},
            {"mp": 1, "w": 1, "l": 0, "pf": 11, "pa": 5, "gd": 6},
        )

        opponent_stats = reports.get_americano_opponent_stats(
            self.group_id, alpha
        )
        by_name = {item["opponent"]: item for item in opponent_stats}
        self.assertEqual(set(by_name), {"Charlie", "Delta"})

        for name in ("Charlie", "Delta"):
            self.assertEqual(
                {key: by_name[name][key] for key in ("mp", "w", "l")},
                {"mp": 1, "w": 1, "l": 0},
            )

    def test_americano_partner_stats_empty_for_player_without_completed_americano(self):
        self.assertEqual(
            reports.get_americano_partner_stats(self.group_id, self.players[0]),
            [],
        )


    def test_americano_opponent_stats_count_each_opponent_individually(self):
        tournament = self.create("americano_doubles", count=4)
        tournament_2 = self.create("americano_doubles", count=4)
        alpha, bravo, charlie, delta = self.players

        fixtures = [
            # Alpha wins against Charlie and Delta.
            (alpha, bravo, charlie, delta, 11, 8),
            # Alpha is on side B and wins against Bravo and Delta.
            (bravo, delta, alpha, charlie, 5, 11),
            # Alpha wins against Bravo and Charlie.
            (alpha, delta, bravo, charlie, 11, 4),
            # Alpha is on side B and loses against Bravo and Charlie.
            (bravo, charlie, alpha, delta, 11, 9),
        ]

        with database.connect() as db:
            match_ids = [
                row["match_id"]
                for row in db.execute(
                    "SELECT match_id FROM matches "
                    "WHERE tournament_id IN (?, ?) "
                    "ORDER BY match_id LIMIT 4",
                    (tournament["tournament_id"], tournament_2["tournament_id"]),
                ).fetchall()
            ]
            self.assertEqual(len(match_ids), 4)

            for match_id, fixture in zip(match_ids, fixtures):
                db.execute("""
                    UPDATE matches
                    SET player_a1=?, player_a2=?,
                        player_b1=?, player_b2=?,
                        score_a=?, score_b=?, status='completed'
                    WHERE match_id=?
                """, (*fixture, match_id))

            db.execute(
                "UPDATE tournaments SET status='completed' "
                "WHERE tournament_id IN (?, ?)",
                (tournament["tournament_id"], tournament_2["tournament_id"]),
            )

        stats = reports.get_americano_opponent_stats(self.group_id, alpha)
        by_name = {item["opponent"]: item for item in stats}

        self.assertEqual(
            {key: by_name["Delta"][key] for key in ("mp", "w", "l")},
            {"mp": 2, "w": 2, "l": 0},
        )
        self.assertEqual(
            {key: by_name["Bravo"][key] for key in ("mp", "w", "l")},
            {"mp": 3, "w": 2, "l": 1},
        )
        self.assertEqual(
            {key: by_name["Charlie"][key] for key in ("mp", "w", "l")},
            {"mp": 3, "w": 2, "l": 1},
        )
        self.assertEqual(by_name["Delta"]["loss_pct"], 0.0)
        self.assertEqual(by_name["Bravo"]["loss_pct"], 33.3)
        self.assertEqual(by_name["Charlie"]["loss_pct"], 33.3)

        lines = reports.format_americano_partner_performance(
            reports.get_americano_partner_stats(self.group_id, alpha),
            stats,
        )
        rendered = "\\n".join(lines)
        self.assertIn("MOST WINS AGAINST", rendered)
        self.assertIn("MOST LOSSES AGAINST", rendered)
        self.assertIn("Delta", rendered)


    def test_americano_player_stats_tables_sort_opponents_by_separate_percentages(self):
        partners = [
            {"partner": "Partner A", "mp": 4, "w": 3, "l": 1, "win_pct": 75.0, "gd": 12},
            {"partner": "Partner B", "mp": 4, "w": 1, "l": 3, "win_pct": 25.0, "gd": -8},
        ]
        opponents = [
            {"opponent": "Rassoul", "mp": 21, "w": 17, "l": 4, "win_pct": 81.0, "loss_pct": 19.0},
            {"opponent": "Eswar", "mp": 18, "w": 12, "l": 6, "win_pct": 66.7, "loss_pct": 33.3},
            {"opponent": "Sakthi", "mp": 16, "w": 11, "l": 5, "win_pct": 68.8, "loss_pct": 31.3},
            {"opponent": "Shankar", "mp": 8, "w": 2, "l": 6, "win_pct": 25.0, "loss_pct": 75.0},
        ]

        rendered = "\\n".join(
            reports.format_americano_partner_performance(partners, opponents)
        )

        wins_section = rendered.split("MOST WINS AGAINST", 1)[1].split(
            "MOST LOSSES AGAINST", 1
        )[0]
        losses_section = rendered.split("MOST LOSSES AGAINST", 1)[1]

        self.assertLess(wins_section.index("Rassoul"), wins_section.index("Sakthi"))
        self.assertLess(wins_section.index("Sakthi"), wins_section.index("Eswar"))
        self.assertLess(losses_section.index("Shankar"), losses_section.index("Eswar"))
        self.assertLess(losses_section.index("Eswar"), losses_section.index("Sakthi"))

        self.assertIn("Win%", wins_section)
        self.assertIn("Loss%", losses_section)
        self.assertIn("<pre>", rendered)
        self.assertIn("Partner A", rendered)
        self.assertIn("Partner B", rendered)


if __name__ == "__main__":
    unittest.main(verbosity=2)
