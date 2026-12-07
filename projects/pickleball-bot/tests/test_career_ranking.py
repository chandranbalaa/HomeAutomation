import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from reports import rank_career_entries


class CareerPodiumScoringTests(unittest.TestCase):
    def make_entry(self, player_id, name, gd, win):
        return {
            "player_id": player_id,
            "player": name,
            "mp": 10,
            "gd_per_match": gd,
            "win_pct": win,
        }

    def test_placements_are_scored_independently(self):
        entries = [
            self.make_entry(1, "Champion", 3.0, 70.0),
            self.make_entry(2, "Runner", 2.0, 60.0),
            self.make_entry(3, "Third", 1.0, 50.0),
            self.make_entry(4, "No Podium", 0.0, 40.0),
        ]

        records = {
            1: {
                "tournaments_played": 3,
                "championships": 1,
                "runner_up": 1,
                "third_place": 0,
                "championship_rate": 100.0 / 3,
            },
            2: {
                "tournaments_played": 3,
                "championships": 0,
                "runner_up": 2,
                "third_place": 0,
                "championship_rate": 0.0,
            },
            3: {
                "tournaments_played": 3,
                "championships": 0,
                "runner_up": 0,
                "third_place": 1,
                "championship_rate": 0.0,
            },
            4: {
                "tournaments_played": 3,
                "championships": 0,
                "runner_up": 0,
                "third_place": 0,
                "championship_rate": 0.0,
            },
        }

        qualified, emerging = rank_career_entries(entries, records)
        by_id = {entry["player_id"]: entry for entry in qualified}

        self.assertEqual(len(qualified), 4)
        self.assertEqual(emerging, [])
        self.assertAlmostEqual(by_id[1]["runner_up_rate"], 100.0 / 3)
        self.assertAlmostEqual(by_id[2]["runner_up_rate"], 200.0 / 3)
        self.assertAlmostEqual(by_id[3]["third_place_rate"], 100.0 / 3)
        self.assertEqual(by_id[4]["third_place_rate"], 0.0)

        self.assertEqual(
            by_id[1]["third_place_percentile"],
            by_id[2]["third_place_percentile"],
        )

        for entry in qualified:
            expected = (
                entry["championship_percentile"] * 0.35
                + entry["runner_up_percentile"] * 0.10
                + entry["third_place_percentile"] * 0.05
                + entry["pd_percentile"] * 0.30
                + entry["win_percentile"] * 0.20
            )
            self.assertAlmostEqual(entry["career_score"], expected)

    def test_emerging_players_have_no_career_score(self):
        entry = self.make_entry(10, "Emerging", 0.0, 50.0)
        entry["mp"] = 5

        qualified, emerging = rank_career_entries(
            [entry],
            {
                10: {
                    "tournaments_played": 2,
                    "championships": 1,
                    "runner_up": 0,
                    "third_place": 1,
                    "championship_rate": 50.0,
                }
            },
        )

        self.assertEqual(qualified, [])
        self.assertEqual(len(emerging), 1)
        self.assertIsNone(emerging[0]["runner_up_percentile"])
        self.assertIsNone(emerging[0]["third_place_percentile"])
        self.assertIsNone(emerging[0]["career_score"])


if __name__ == "__main__":
    unittest.main()
