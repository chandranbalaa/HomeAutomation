import random
from itertools import combinations
import sys
import unittest
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from scheduler import (
    _schedule_new_format_fixtures_round_based,
    generate_singles_fixtures,
    generate_fixed_doubles_fixtures,
)


class RoundBasedSolverTests(unittest.TestCase):

    def check_schedule(self, raw, result, courts):
        self.assertEqual(len(result), len(raw))

        original = Counter(
            tuple(sorted({
                item["player_a1"],
                item["player_a2"],
                item["player_b1"],
                item["player_b2"],
            }))
            for item in raw
        )
        scheduled = Counter(
            tuple(sorted({
                item["player_a1"],
                item["player_a2"],
                item["player_b1"],
                item["player_b2"],
            }))
            for item in result
        )
        self.assertEqual(scheduled, original)

        rounds = defaultdict(list)
        for item in result:
            rounds[item["round_number"]].append(item)

        for matches in rounds.values():
            self.assertLessEqual(len(matches), courts)
            used = set()

            for match in matches:
                players = {
                    match["player_a1"],
                    match["player_a2"],
                    match["player_b1"],
                    match["player_b2"],
                }
                self.assertFalse(used & players)
                used.update(players)

            self.assertEqual(
                sorted(item["court_number"] for item in matches),
                list(range(1, len(matches) + 1)),
            )

        return rounds

    def test_singles_eight_players(self):
        raw = [
            {
                "player_a1": a,
                "player_a2": a,
                "player_b1": b,
                "player_b2": b,
            }
            for a, b in combinations(range(1, 9), 2)
        ]
        for seed in range(101, 111):
            with self.subTest(seed=seed):
                result = _schedule_new_format_fixtures_round_based(
                    raw, 3, random.Random(seed)
                )
                rounds = self.check_schedule(raw, result, 3)

                self.assertEqual(len(rounds), 10)
                self.assertEqual(
                    sorted(len(matches) for matches in rounds.values()),
                    [1] + [3] * 9,
                )

    def test_fixed_doubles_eight_players(self):
        raw = generate_fixed_doubles_fixtures(
            list(range(1, 9)), court_count=3
        )
        result = _schedule_new_format_fixtures_round_based(
            raw, 3, random.Random(102)
        )
        rounds = self.check_schedule(raw, result, 3)

        self.assertEqual(len(result), 6)
        self.assertEqual(len(rounds), 3)
        self.assertTrue(
            all(len(matches) == 2 for matches in rounds.values())
        )


if __name__ == "__main__":
    unittest.main()
