import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from database import _validate_tournament_fixtures


class FixtureValidationTests(unittest.TestCase):

    def doubles_match(self, number, round_number, court_number, players):
        return {
            "match_number": number,
            "round_number": round_number,
            "court_number": court_number,
            "player_a1": players[0],
            "player_a2": players[1],
            "player_b1": players[2],
            "player_b2": players[3],
        }

    def singles_match(self, number, round_number, court_number, a, b):
        return {
            "match_number": number,
            "round_number": round_number,
            "court_number": court_number,
            "player_a1": a,
            "player_a2": a,
            "player_b1": b,
            "player_b2": b,
        }

    def test_valid_singles_schedule(self):
        fixtures = [
            self.singles_match(1, 1, 1, 1, 2),
            self.singles_match(2, 1, 2, 3, 4),
        ]
        self.assertTrue(
            _validate_tournament_fixtures([1, 2, 3, 4], fixtures, 2, "singles")
        )

    def test_valid_fixed_doubles_schedule(self):
        fixtures = [
            self.doubles_match(1, 1, 1, [1, 2, 3, 4]),
            self.doubles_match(2, 1, 2, [5, 6, 7, 8]),
        ]
        self.assertTrue(
            _validate_tournament_fixtures(
                list(range(1, 9)), fixtures, 3, "fixed_doubles"
            )
        )

    def test_valid_americano_schedule(self):
        fixtures = [
            self.doubles_match(1, 1, 1, [1, 2, 3, 4]),
            self.doubles_match(2, 1, 2, [5, 6, 7, 8]),
        ]
        self.assertTrue(
            _validate_tournament_fixtures(
                list(range(1, 9)), fixtures, 2, "americano_doubles"
            )
        )

    def test_rejects_too_many_matches_on_a_round(self):
        fixtures = [
            self.doubles_match(1, 1, 1, [1, 2, 3, 4]),
            self.doubles_match(2, 1, 2, [5, 6, 7, 8]),
            self.doubles_match(3, 1, 3, [9, 10, 11, 12]),
        ]
        with self.assertRaisesRegex(ValueError, "only 2 courts"):
            _validate_tournament_fixtures(
                list(range(1, 13)), fixtures, 2, "americano_doubles"
            )

    def test_rejects_player_repeated_in_same_round(self):
        fixtures = [
            self.doubles_match(1, 1, 1, [1, 2, 3, 4]),
            self.doubles_match(2, 1, 2, [1, 5, 6, 7]),
        ]
        with self.assertRaisesRegex(ValueError, "more than once in round"):
            _validate_tournament_fixtures(
                list(range(1, 8)), fixtures, 2, "fixed_doubles"
            )

    def test_rejects_nonconsecutive_courts(self):
        fixtures = [
            self.doubles_match(1, 1, 1, [1, 2, 3, 4]),
            self.doubles_match(2, 1, 3, [5, 6, 7, 8]),
        ]
        with self.assertRaisesRegex(ValueError, "consecutive"):
            _validate_tournament_fixtures(
                list(range(1, 9)), fixtures, 3, "americano_doubles"
            )

    def test_rejects_round_number_gaps(self):
        fixtures = [
            self.doubles_match(1, 1, 1, [1, 2, 3, 4]),
            self.doubles_match(2, 3, 1, [5, 6, 7, 8]),
        ]
        with self.assertRaisesRegex(ValueError, "round numbers"):
            _validate_tournament_fixtures(
                list(range(1, 9)), fixtures, 1, "americano_doubles"
            )

    def test_rejects_invalid_singles_player_fields(self):
        fixtures = [{
            "match_number": 1,
            "round_number": 1,
            "court_number": 1,
            "player_a1": 1,
            "player_a2": 2,
            "player_b1": 3,
            "player_b2": 3,
        }]
        with self.assertRaisesRegex(ValueError, "Singles match"):
            _validate_tournament_fixtures(
                [1, 2, 3], fixtures, 1, "singles"
            )

    def test_rejects_missing_selected_player(self):
        fixtures = [
            self.singles_match(1, 1, 1, 1, 2),
        ]
        with self.assertRaisesRegex(ValueError, "players are missing"):
            _validate_tournament_fixtures(
                [1, 2, 3], fixtures, 1, "singles"
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
