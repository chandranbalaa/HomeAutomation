import unittest

from match_display import format_court_match


class MatchDisplayTests(unittest.TestCase):

    def test_singles_layout_and_score(self):
        match = {
            "format": "singles",
            "match_number": 1,
            "team_a1": "Balachandran Lakshmanan",
            "team_b1": "Eswar",
            "status": "completed",
            "score_a": 15,
            "score_b": 12,
        }
        result = format_court_match(match, html_mode=False)

        self.assertIn("MATCH 01", result)
        self.assertIn("🔵 Balachandran Lakshmanan", result)
        self.assertIn("⚡", result)
        self.assertIn("🔴 Eswar", result)
        self.assertIn("15 – 12", result)
        self.assertNotIn("┌", result)
        self.assertNotIn("Court", result)

    def test_doubles_layout_and_pending_status(self):
        match = {
            "format": "americano_doubles",
            "match_number": 2,
            "team_a1": "Jawahar",
            "team_a2": "Kisore",
            "team_b1": "Bala",
            "team_b2": "Vignesh",
            "status": "scheduled",
        }
        result = format_court_match(match, html_mode=False)

        self.assertIn("MATCH 02", result)
        self.assertIn("🔵 Jawahar • Kisore", result)
        self.assertIn("⚡", result)
        self.assertIn("🔴 Bala • Vignesh", result)
        self.assertIn("⏳", result)
        self.assertNotIn("VS", result)

    def test_html_escapes_player_names(self):
        match = {
            "format": "singles",
            "match_number": 3,
            "team_a1": "A&B",
            "team_b1": "Player",
        }
        result = format_court_match(match)

        self.assertIn("A&amp;B", result)
        self.assertNotIn("A&B", result)

    def test_round_and_revenge_details(self):
        match = {
            "format": "singles",
            "match_number": 4,
            "team_a1": "Bala",
            "team_b1": "Eswar",
            "round_number": 3,
            "is_revenge": True,
        }
        result = format_court_match(match, include_round=True)

        self.assertIn("Round 3", result)
        self.assertIn("REVENGE", result)

    def test_forfeit_and_abandonment_details(self):
        forfeited = {
            "match_number": 5,
            "team_a1": "Bala",
            "team_b1": "Eswar",
            "status": "forfeited",
            "forfeiting_side": 2,
            "forfeit_reason": "No show",
        }
        abandoned = {
            "match_number": 6,
            "team_a1": "Bala",
            "team_b1": "Eswar",
            "status": "abandoned",
            "abandonment_reason": "Weather",
        }

        self.assertIn("Side 2 forfeited", format_court_match(forfeited))
        self.assertIn("No show", format_court_match(forfeited))
        self.assertIn("Weather", format_court_match(abandoned))


if __name__ == "__main__":
    unittest.main()
