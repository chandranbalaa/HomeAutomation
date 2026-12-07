import sys
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import database
import reports


class RCHardeningTests(unittest.TestCase):

    def setUp(self):
        self.original_db_path = database.DB_PATH
        self.temp_dir = tempfile.TemporaryDirectory(prefix="pb-rc-hardening-")
        database.DB_PATH = Path(self.temp_dir.name) / "test.db"
        database.initialize()

        self.group_id = -100987654
        database.register_group(self.group_id, "RC Hardening Tests")
        self.players = [
            database.add_player(self.group_id, name)[0]["player_id"]
            for name in ("Alpha", "Bravo", "Charlie", "Delta",
                         "Echo", "Foxtrot")
        ]

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def create(self, fmt, players=None, **kwargs):
        return database.create_tournament(
            group_id=self.group_id,
            player_ids=players or self.players[:4],
            tournament_format=fmt,
            **kwargs,
        )

    def first_match(self, tournament):
        with database.connect() as db:
            return db.execute(
                """SELECT match_id FROM matches
                   WHERE tournament_id = ?
                   ORDER BY match_number LIMIT 1""",
                (tournament["tournament_id"],),
            ).fetchone()["match_id"]

    def test_score_submission_creates_exactly_one_audit_record(self):
        tournament = self.create(
            "singles", players=self.players[:2],
            scoring_type="rally_point",
        )
        match_id = self.first_match(tournament)

        database.record_score(
            self.group_id, 15, 10,
            submitted_by=123, code=tournament["code"],
            match_id=match_id,
        )

        with self.assertRaises(ValueError):
            database.record_score(
                self.group_id, 15, 10,
                submitted_by=456, code=tournament["code"],
                match_id=match_id,
            )

        with database.connect() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM score_audit WHERE match_id = ?",
                (match_id,),
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_americano_targets_11_15_and_21(self):
        for target in (11, 15, 21):
            with self.subTest(target=target):
                tournament = self.create(
                    "americano_doubles",
                    points_target=target,
                )
                match_id = self.first_match(tournament)
                result = database.record_score(
                    self.group_id, target, target - 2,
                    code=tournament["code"], match_id=match_id,
                )
                self.assertEqual(result["match"]["score_a"], target)
                self.assertEqual(result["match"]["score_b"], target - 2)

    def test_player_in_active_tournament_cannot_be_removed(self):
        self.create(
            "singles", players=self.players[:2],
            scoring_type="service_point",
        )
        with self.assertRaises(ValueError):
            database.remove_player(self.group_id, "Alpha")

    def test_fixed_doubles_partnerships_remain_fixed(self):
        tournament = self.create(
            "fixed_doubles",
            players=self.players[:6],
            scoring_type="rally_point",
            revenge_round=True,
        )
        _, fixtures = database.get_fixtures(
            self.group_id, tournament["code"]
        )

        partners = {}
        for match in fixtures:
            pairs = (
                (match["player_a1"], match["player_a2"]),
                (match["player_b1"], match["player_b2"]),
            )
            for first, second in pairs:
                self.assertNotEqual(first, second)
                self.assertEqual(partners.get(first, second), second)
                self.assertEqual(partners.get(second, first), first)
                partners[first] = second
                partners[second] = first

        self.assertEqual(len(partners), 6)

    def test_no_player_is_scheduled_on_two_courts_in_same_round(self):
        tournament = self.create(
            "singles", players=self.players[:6],
            scoring_type="rally_point",
        )
        _, fixtures = database.get_fixtures(
            self.group_id, tournament["code"]
        )

        rounds = {}
        for match in fixtures:
            round_number = match["round_number"]
            participants = {
                match["player_a1"], match["player_b1"]
            }
            seen = rounds.setdefault(round_number, set())
            self.assertFalse(seen & participants)
            seen.update(participants)

    def test_excel_report_is_a_valid_workbook(self):
        tournament = self.create(
            "singles", players=self.players[:2],
            scoring_type="rally_point",
        )
        buffer = reports.create_excel_report(
            self.group_id, tournament["code"]
        )

        self.assertTrue(zipfile.is_zipfile(buffer))
        buffer.seek(0)

        from openpyxl import load_workbook
        workbook = load_workbook(buffer, read_only=True)
        self.assertIn("Fixtures", workbook.sheetnames)
        self.assertIn("Results", workbook.sheetnames)
        self.assertIn("Leaderboard", workbook.sheetnames)
        workbook.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
