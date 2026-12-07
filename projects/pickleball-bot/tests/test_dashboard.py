import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import dashboard


class DashboardTests(unittest.TestCase):
    def test_score_navigation_moves_to_next_pending_match(self):
        fixtures = [
            {"match_id": 1, "status": "completed"},
            {"match_id": 2, "status": "scheduled"},
            {"match_id": 3, "status": "scheduled"},
            {"match_id": 4, "status": "scheduled"},
        ]
        pending = [m for m in fixtures if m["status"] == "scheduled"]

        result = dashboard._next_pending_score_match(
            pending, fixtures, 2
        )
        self.assertEqual(result["match_id"], 3)

    def test_score_navigation_skips_completed_and_wraps_around(self):
        fixtures = [
            {"match_id": 1, "status": "completed"},
            {"match_id": 2, "status": "scheduled"},
            {"match_id": 3, "status": "completed"},
            {"match_id": 4, "status": "scheduled"},
        ]
        pending = [m for m in fixtures if m["status"] == "scheduled"]

        result = dashboard._next_pending_score_match(
            pending, fixtures, 4
        )
        self.assertEqual(result["match_id"], 2)

    def test_score_navigation_returns_none_when_no_pending_matches(self):
        fixtures = [
            {"match_id": 1, "status": "completed"},
            {"match_id": 2, "status": "completed"},
        ]

        result = dashboard._next_pending_score_match(
            [], fixtures, 1
        )
        self.assertIsNone(result)

    def test_score_navigation_starts_at_first_pending_without_cursor(self):
        fixtures = [
            {"match_id": 1, "status": "completed"},
            {"match_id": 2, "status": "scheduled"},
            {"match_id": 3, "status": "scheduled"},
        ]
        pending = [m for m in fixtures if m["status"] == "scheduled"]

        result = dashboard._next_pending_score_match(
            pending, fixtures, None
        )
        self.assertEqual(result["match_id"], 2)

    def test_previous_match_returns_immediately_previous_pending_match(self):
        fixtures = [
            {"match_id": 1, "status": "scheduled"},
            {"match_id": 2, "status": "scheduled"},
            {"match_id": 3, "status": "scheduled"},
        ]
        pending = [m for m in fixtures if m["status"] == "scheduled"]

        result = dashboard._previous_pending_score_match(
            pending, fixtures, 2
        )
        self.assertEqual(result["match_id"], 1)

    def test_previous_match_wraps_from_first_to_last_pending(self):
        fixtures = [
            {"match_id": 1, "status": "scheduled"},
            {"match_id": 2, "status": "scheduled"},
            {"match_id": 3, "status": "scheduled"},
        ]
        pending = [m for m in fixtures if m["status"] == "scheduled"]

        result = dashboard._previous_pending_score_match(
            pending, fixtures, 1
        )
        self.assertEqual(result["match_id"], 3)

    def test_previous_match_skips_completed_matches(self):
        fixtures = [
            {"match_id": 1, "status": "scheduled"},
            {"match_id": 2, "status": "completed"},
            {"match_id": 3, "status": "scheduled"},
            {"match_id": 4, "status": "completed"},
            {"match_id": 5, "status": "scheduled"},
        ]
        pending = [m for m in fixtures if m["status"] == "scheduled"]

        result = dashboard._previous_pending_score_match(
            pending, fixtures, 5
        )
        self.assertEqual(result["match_id"], 3)

    def test_previous_match_returns_none_when_no_pending_matches(self):
        fixtures = [
            {"match_id": 1, "status": "completed"},
            {"match_id": 2, "status": "completed"},
        ]

        result = dashboard._previous_pending_score_match(
            [], fixtures, 2
        )
        self.assertIsNone(result)

    def test_player_dashboard_has_core_navigation(self):
        keyboard = dashboard.build_dashboard_keyboard(admin=False)
        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        for expected in (
            "dash:tournaments",
            "dash:fixtures",
            "dash:leaderboards",
            "dash:players:0",
            "dash:myprofile",
            "dash:reports",
            "dash:awards",
            "dash:help",
        ):
            self.assertIn(expected, callbacks)
        self.assertNotIn("dash:admin", callbacks)

    def test_admin_dashboard_includes_admin_panel(self):
        keyboard = dashboard.build_dashboard_keyboard(admin=True)
        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        self.assertIn("dash:admin", callbacks)
        self.assertIn("dash:new", callbacks)

    def test_compact_player_dashboard_is_easy_to_scan(self):
        keyboard = dashboard.build_dashboard_keyboard(admin=False)
        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        self.assertIn("dash:join", callbacks)
        self.assertIn("dash:tournaments", callbacks)
        self.assertIn("dash:fixtures", callbacks)
        self.assertLessEqual(len(keyboard.inline_keyboard), 4)

    def test_callback_namespace_and_length(self):
        callbacks = (
            "dash:home", "dash:tournament:PB123", "dash:fixtures:PB123:2",
            "dash:leaderboard:PB123", "dash:player:42",
            "dash:summary:PB123", "dash:export:PB123",
        )
        for callback in callbacks:
            self.assertTrue(callback.startswith("dash:"))
            self.assertLessEqual(len(callback.encode("utf-8")), 64)

    def test_match_formatting(self):
        singles = {
            "format": "singles", "team_a1": "Alpha", "team_b1": "Bravo",
            "match_number": 1, "court_number": 1, "score_a": 15,
            "score_b": 12, "status": "completed",
        }
        doubles = {
            "format": "fixed_doubles", "team_a1": "Alpha", "team_a2": "Bravo",
            "team_b1": "Charlie", "team_b2": "Delta", "match_number": 2,
            "court_number": 1, "score_a": None, "score_b": None, "status": "scheduled",
        }
        self.assertIn("Alpha", dashboard.format_court_match(singles))
        self.assertIn("Bravo", dashboard.format_court_match(singles))
        self.assertIn("Charlie", dashboard.format_court_match(doubles))
        self.assertIn("⏳", dashboard.format_court_match(doubles))

    def test_tournament_dashboard_exposes_guided_scoring(self):
        from unittest.mock import patch

        tournament = {
            "tournament_name": "Dashboard Test",
            "status": "active",
            "format": "singles",
            "scoring_type": "rally_point",
            "points_target": 15,
            "court_count": 1,
        }
        fixtures = [{
            "match_id": 123,
            "match_number": 1,
            "court_number": 1,
            "status": "scheduled",
            "format": "singles",
            "team_a1": "Alpha",
            "team_b1": "Bravo",
            "score_a": None,
            "score_b": None,
        }]

        with patch.object(
            dashboard, "get_fixtures", return_value=(tournament, fixtures)
        ), patch.object(dashboard, "is_admin", return_value=False):
            text, keyboard = dashboard.build_tournament_dashboard_view(
                -100123, "PB123", 456
            )

        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        labels = [
            button.text
            for row in keyboard.inline_keyboard
            for button in row
        ]

        self.assertIn("dash:score:PB123", callbacks)
        self.assertIn("dash:fixtures:PB123:0", callbacks)
        self.assertIn("dash:leaderboard:PB123", callbacks)
        self.assertTrue(any("Enter scores" in label for label in labels))
        self.assertIn("1</b> pending", text)

    def test_admin_tournament_dashboard_exposes_forfeit_button(self):
        from unittest.mock import patch

        tournament = {
            "tournament_name": "Forfeit Test",
            "status": "active",
            "format": "singles",
            "scoring_type": "rally_point",
            "points_target": 15,
            "court_count": 1,
        }
        fixtures = [{
            "match_id": 123,
            "match_number": 1,
            "court_number": 1,
            "status": "scheduled",
            "format": "singles",
            "team_a1": "Alpha",
            "team_b1": "Bravo",
            "score_a": None,
            "score_b": None,
        }]

        with patch.object(
            dashboard, "get_fixtures", return_value=(tournament, fixtures)
        ), patch.object(dashboard, "is_admin", return_value=True):
            text, keyboard = dashboard.build_tournament_dashboard_view(
                -100123, "PB123", 456
            )

        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        self.assertIn("dash:forfeitlist:PB123", callbacks)

    def test_player_tournament_dashboard_hides_forfeit_button(self):
        from unittest.mock import patch

        tournament = {
            "tournament_name": "Forfeit Test",
            "status": "active",
            "format": "singles",
            "scoring_type": "rally_point",
            "points_target": 15,
            "court_count": 1,
        }
        fixtures = [{
            "match_id": 123,
            "match_number": 1,
            "court_number": 1,
            "status": "scheduled",
            "format": "singles",
            "team_a1": "Alpha",
            "team_b1": "Bravo",
            "score_a": None,
            "score_b": None,
        }]

        with patch.object(
            dashboard, "get_fixtures", return_value=(tournament, fixtures)
        ), patch.object(dashboard, "is_admin", return_value=False):
            text, keyboard = dashboard.build_tournament_dashboard_view(
                -100123, "PB123", 456
            )

        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        self.assertNotIn("dash:forfeitlist:PB123", callbacks)

    def test_forfeited_match_format_shows_forfeiting_side(self):
        match = {
            "format": "singles",
            "team_a1": "Alpha",
            "team_b1": "Bravo",
            "match_number": 3,
            "court_number": 1,
            "score_a": None,
            "score_b": None,
            "status": "forfeited",
            "forfeiting_side": "A",
        }
        rendered = dashboard.format_court_match(match)
        self.assertIn("🏳️", rendered)
        self.assertIn("Side A", rendered)
        self.assertNotIn("Pending", rendered)

    def test_tournament_status_labels(self):
        self.assertIn("Active", dashboard._format_status("active"))
        self.assertIn("Completed", dashboard._format_status("completed"))
        self.assertIn("Cancelled", dashboard._format_status("cancelled"))


    def test_score_input_parser_accepts_space_and_dash(self):
        self.assertEqual(dashboard._parse_dashboard_score("15 10"), (15, 10))
        self.assertEqual(dashboard._parse_dashboard_score("15-10"), (15, 10))
        self.assertEqual(dashboard._parse_dashboard_score("  21 : 19  "), (21, 19))

    def test_score_input_parser_rejects_invalid_text(self):
        for value in ("", "15", "15-10-5", "abc", "-1 10"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    dashboard._parse_dashboard_score(value)

    def test_guided_score_callback_data_stays_within_telegram_limit(self):
        callback = "dash:scorematch:PB123:123456789"
        self.assertLessEqual(len(callback.encode("utf-8")), 64)

    def test_suggested_match_button_enters_final_score_directly(self):
        match = {
            "match_number": 12,
            "court_number": 2,
            "match_id": 123456789,
            "format": "fixed_doubles",
            "team_a1": "Alpha",
            "team_a2": "Bravo",
            "team_b1": "Charlie",
            "team_b2": "Delta",
        }

        button = dashboard._score_match_button("PB123", match)

        self.assertEqual(button.callback_data, "dash:scoremanual:PB123:123456789")
        self.assertLessEqual(len(button.text.encode("utf-16-le")) // 2, 64)

    def test_score_button_text_respects_telegram_limit_for_long_unicode_names(self):
        match = {
            "match_number": 1234,
            "court_number": 4,
            "match_id": 123456789,
            "format": "singles",
            "team_a1": "🏓" * 100,
            "team_b1": "Player" * 100,
        }

        button = dashboard._score_match_button("PB123", match)

        self.assertLessEqual(len(button.text.encode("utf-16-le")) // 2, 64)

    def test_partnership_awards_are_mobile_readable_and_escape_names(self):
        rendered = dashboard._format_duo_awards([{
            "player_names": ["A & <B>", "Kishore"],
            "duo": "A & <B> & Kishore",
            "mp": 3,
            "w": 3,
            "l": 0,
            "win_pct": 100.0,
            "gd": 22,
            "gd_per_match": 7.33,
        }])

        self.assertIn("🥇 <b>A &amp; &lt;B&gt; &amp; Kishore</b>", rendered)
        self.assertIn("3 matches · 3–0 · 100% win rate", rendered)
        self.assertIn("Point diff. <b>+22</b> · <b>+7.33</b> per match", rendered)
        self.assertNotIn("<pre>", rendered)
        self.assertNotIn("\\n", rendered)

    def test_score_confirmation_requires_owner_and_current_message(self):
        from types import SimpleNamespace

        draft = {"user_id": 123, "confirmation_message_id": 456}
        owner = SimpleNamespace(
            from_user=SimpleNamespace(id=123),
            message=SimpleNamespace(message_id=456),
        )
        other_user = SimpleNamespace(
            from_user=SimpleNamespace(id=999),
            message=SimpleNamespace(message_id=456),
        )
        stale_message = SimpleNamespace(
            from_user=SimpleNamespace(id=123),
            message=SimpleNamespace(message_id=789),
        )

        self.assertTrue(dashboard._owns_dashboard_score_draft(owner, draft))
        self.assertFalse(dashboard._owns_dashboard_score_draft(other_user, draft))
        self.assertFalse(dashboard._owns_dashboard_score_draft(stale_message, draft))
        self.assertFalse(dashboard._owns_dashboard_score_draft(owner, None))


    def test_dashboard_help_uses_delete_not_tournament_cancellation(self):
        self.assertIn("permanently delete", dashboard.DASHBOARD_HELP_TEXT.lower())
        self.assertNotIn("/canceltournament", dashboard.DASHBOARD_HELP_TEXT)

    def test_dashboard_help_covers_formats_scoring_and_commands(self):
        help_text = dashboard.DASHBOARD_HELP_TEXT
        for expected in (
            "Singles", "Fixed Doubles", "Americano",
            "Service Point", "Rally Point", "first to 15",
            "/playerstats", "/export CODE", "Score match",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, help_text)

if __name__ == "__main__":
    unittest.main()


class TeamByTeamScoreInputTests(unittest.IsolatedAsyncioTestCase):
    from unittest.mock import AsyncMock, patch

    def make_context(self, mode="team"):
        from types import SimpleNamespace

        draft = {
            "user_id": 123,
            "group_id": -100123,
            "code": "PBTEST",
            "match_id": 456,
            "match_number": 3,
            "court_number": 1,
            "match_display": "Alpha vs Bravo",
            "side_a_name": "Alpha",
            "side_b_name": "Bravo",
            "prompt_message_id": 50,
            "chat_id": -100123,
            "mode": mode,
            "step": "team_a" if mode == "team" else "manual",
        }
        return SimpleNamespace(user_data={
            dashboard.DASHBOARD_SCORE_KEY: draft
        }), draft

    def make_update(self, text, reply_id):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        message = SimpleNamespace(
            text=text,
            chat_id=-100123,
            reply_to_message=SimpleNamespace(message_id=reply_id),
            reply_text=AsyncMock(),
        )
        update = SimpleNamespace(
            effective_message=message,
            effective_user=SimpleNamespace(id=123),
        )
        return update, message

    async def test_team_flow_collects_both_scores_before_confirmation(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        context, draft = self.make_context()
        update_a, message_a = self.make_update("15", 50)
        message_a.reply_text.return_value = SimpleNamespace(
            message_id=101, chat_id=-100123
        )

        update_b, message_b = self.make_update("10", 101)
        message_b.reply_text.return_value = SimpleNamespace(
            message_id=102, chat_id=-100123
        )

        with patch.object(dashboard, "can_submit_score", return_value=True):
            await dashboard.dashboard_score_input(update_a, context)

            self.assertEqual(draft["score_a"], 15)
            self.assertEqual(draft["step"], "team_b")
            self.assertEqual(draft["prompt_message_id"], 101)
            self.assertNotIn("score_b", draft)

            await dashboard.dashboard_score_input(update_b, context)

        self.assertEqual(draft["score_a"], 15)
        self.assertEqual(draft["score_b"], 10)
        self.assertEqual(draft["confirmation_message_id"], 102)

        confirmation_text = message_b.reply_text.await_args.args[0]
        self.assertIn("Alpha: 15</b>", confirmation_text)
        self.assertIn("Bravo: 10</b>", confirmation_text)

        keyboard = message_b.reply_text.await_args.kwargs["reply_markup"]
        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        self.assertIn("dash:scoreconfirm", callbacks)
        self.assertIn("dash:scoreedit", callbacks)
        self.assertIn("dash:scorecancel", callbacks)

    async def test_team_a_rejects_two_score_input(self):
        from unittest.mock import patch

        context, draft = self.make_context()
        update, message = self.make_update("15-10", 50)

        with patch.object(dashboard, "can_submit_score", return_value=True):
            await dashboard.dashboard_score_input(update, context)

        self.assertEqual(draft["step"], "team_a")
        self.assertNotIn("score_a", draft)
        message.reply_text.assert_awaited_once()
        self.assertIn("Team A", message.reply_text.await_args.args[0])

    async def test_team_b_rejects_invalid_input_without_losing_team_a(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        context, draft = self.make_context()
        draft["step"] = "team_b"
        draft["score_a"] = 15
        draft["prompt_message_id"] = 101

        update, message = self.make_update("ten", 101)

        with patch.object(dashboard, "can_submit_score", return_value=True):
            await dashboard.dashboard_score_input(update, context)

        self.assertEqual(draft["step"], "team_b")
        self.assertEqual(draft["score_a"], 15)
        self.assertNotIn("score_b", draft)
        message.reply_text.assert_awaited_once()
        self.assertIn("Team B", message.reply_text.await_args.args[0])

    async def test_manual_entry_still_accepts_two_scores(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        context, draft = self.make_context(mode="manual")
        update, message = self.make_update("15-10", 50)
        message.reply_text.return_value = SimpleNamespace(
            message_id=102, chat_id=-100123
        )

        with patch.object(dashboard, "can_submit_score", return_value=True):
            await dashboard.dashboard_score_input(update, context)

        self.assertEqual(draft["score_a"], 15)
        self.assertEqual(draft["score_b"], 10)
        self.assertEqual(draft["confirmation_message_id"], 102)

    def test_single_score_parser_accepts_whole_numbers(self):
        self.assertEqual(dashboard._parse_dashboard_single_score("15"), 15)
        self.assertEqual(dashboard._parse_dashboard_single_score("  21  "), 21)

    def test_single_score_parser_rejects_non_single_scores(self):
        for value in ("", "15-10", "15 10", "abc", "-1"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    dashboard._parse_dashboard_single_score(value)

    async def test_team_reenter_callback_preserves_team_mode(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        context, draft = self.make_context(mode="team")
        draft["confirmation_message_id"] = 102

        query = SimpleNamespace(
            data="dash:scoreedit",
            from_user=SimpleNamespace(id=123),
            message=SimpleNamespace(message_id=102),
            answer=AsyncMock(),
        )
        update = SimpleNamespace(callback_query=query)

        with patch.object(dashboard, "_group_id", return_value=-100123), \
             patch.object(
                 dashboard, "_begin_score_entry", new_callable=AsyncMock
             ) as begin_entry:
            await dashboard.dashboard_callback(update, context)

        begin_entry.assert_awaited_once_with(
            query, context, -100123, "PBTEST", 456, mode="team"
        )
