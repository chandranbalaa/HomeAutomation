import sys
import unittest
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from scheduler import (
    generate_fixtures,
    generate_singles_fixtures,
    generate_fixed_doubles_fixtures,
)


class ParallelSchedulerTests(unittest.TestCase):

    def check_parallel_rounds(self, fixtures, expected_courts):
        rounds = defaultdict(list)

        for match in fixtures:
            rounds[match["round_number"]].append(match)

        for matches in rounds.values():
            self.assertLessEqual(len(matches), expected_courts)

            seen = set()
            for match in matches:
                players = {
                    match["player_a1"],
                    match["player_a2"],
                    match["player_b1"],
                    match["player_b2"],
                }
                self.assertFalse(seen & players)
                seen.update(players)

            self.assertEqual(
                sorted(m["court_number"] for m in matches),
                list(range(1, len(matches) + 1)),
            )

        return rounds

    def test_americano_8_players_2_courts(self):
        players = list(range(1, 9))
        fixtures = generate_fixtures(players, 2, "all_combinations")
        rounds = self.check_parallel_rounds(fixtures, 2)

        self.assertEqual(len(fixtures), 14)
        self.assertEqual(len(rounds), 7)
        self.assertTrue(all(len(matches) == 2 for matches in rounds.values()))

        partnerships = Counter()
        for match in fixtures:
            partnerships[tuple(sorted((
                match["player_a1"], match["player_a2"]
            )))] += 1
            partnerships[tuple(sorted((
                match["player_b1"], match["player_b2"]
            )))] += 1

        self.assertEqual(len(partnerships), 28)
        self.assertTrue(all(count == 1 for count in partnerships.values()))

    def test_americano_12_players_3_courts(self):
        fixtures = generate_fixtures(
            list(range(1, 13)), 3, "all_combinations"
        )
        rounds = self.check_parallel_rounds(fixtures, 3)

        self.assertEqual(len(fixtures), 33)
        self.assertEqual(len(rounds), 11)
        self.assertTrue(all(len(matches) == 3 for matches in rounds.values()))

    def test_americano_16_players_4_courts(self):
        fixtures = generate_fixtures(
            list(range(1, 17)), 4, "all_combinations"
        )
        rounds = self.check_parallel_rounds(fixtures, 4)

        self.assertEqual(len(fixtures), 60)
        self.assertEqual(len(rounds), 15)
        self.assertTrue(all(len(matches) == 4 for matches in rounds.values()))

    def test_singles_8_players_3_courts(self):
        fixtures = generate_singles_fixtures(
            list(range(1, 9)), court_count=3
        )
        rounds = self.check_parallel_rounds(fixtures, 3)

        self.assertEqual(len(fixtures), 28)
        round_sizes = sorted(
            (len(matches) for matches in rounds.values()),
            reverse=True,
        )
        self.assertEqual(round_sizes, [3] * 9 + [1])

    def test_fixed_doubles_8_players_2_courts(self):
        fixtures = generate_fixed_doubles_fixtures(
            list(range(1, 9)), court_count=2
        )
        rounds = self.check_parallel_rounds(fixtures, 2)

        self.assertEqual(len(fixtures), 6)
        self.assertTrue(all(len(matches) == 2 for matches in rounds.values()))

    def test_fixed_doubles_8_players_3_courts_uses_two_available_matches(self):
        fixtures = generate_fixed_doubles_fixtures(
            list(range(1, 9)), court_count=3
        )
        rounds = self.check_parallel_rounds(fixtures, 3)

        self.assertEqual(len(fixtures), 6)
        self.assertTrue(all(len(matches) == 2 for matches in rounds.values()))


if __name__ == "__main__":
    unittest.main()
