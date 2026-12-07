import io
import json
import errno
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing, redirect_stderr
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import samsung_tv_notify as notifier
import samsung_tv_youtube_restrict as restrict


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self):
        return self.body


class UsageReminderTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.state_path = Path(self.temp_dir.name) / "reminders.json"
        self.state_patch = patch.object(restrict, "REMINDER_STATE_PATH", self.state_path)
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)

    def test_sends_current_usage_and_does_not_repeat_milestone(self):
        with patch.object(restrict, "send_tizen_notification") as send:
            milestone = restrict.send_usage_reminder("2026-12-07", 17, 60)
            second_milestone = restrict.send_usage_reminder("2026-12-07", 20, 60)

        self.assertEqual(milestone, 15)
        self.assertIsNone(second_milestone)
        send.assert_called_once_with("Ilan, 17 minutes used!\n43 minutes remaining today.")
        self.assertEqual(
            json.loads(self.state_path.read_text())["sent_milestones"],
            [15],
        )

    def test_coalesces_missed_milestones_and_resets_each_day(self):
        with patch.object(restrict, "send_tizen_notification") as send:
            milestone = restrict.send_usage_reminder("2026-12-07", 32, 60)
            next_day_milestone = restrict.send_usage_reminder("2026-12-08", 32, 60)

        self.assertEqual(milestone, 30)
        self.assertEqual(next_day_milestone, 30)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(
            json.loads(self.state_path.read_text()),
            {"date": "2026-12-08", "sent_milestones": [15, 30]},
        )

    def test_failed_notification_does_not_mark_milestone_sent(self):
        with patch.object(
            restrict, "send_tizen_notification", side_effect=RuntimeError("offline")
        ):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                restrict.send_usage_reminder("2026-12-07", 15, 60)

        self.assertFalse(self.state_path.exists())

    def test_tizen_notification_uses_readable_translucent_box_overlay(self):
        token_path = Path(self.temp_dir.name) / "token"
        token_path.write_text("test-token")
        with (
            patch.object(notifier, "TOKEN_PATH", token_path),
            patch.object(
                notifier,
                "urlopen",
                return_value=FakeResponse(b'{"ok": true, "warnings": []}'),
            ) as urlopen,
        ):
            notifier.send_notification(
                "Ilan, 15 minutes used!\n45 minutes remaining today."
            )

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, notifier.NOTIFIER_URL)
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(payload["duration"], 15)
        self.assertGreater(payload["w"], 120)
        self.assertGreater(payload["h"], 76)
        self.assertEqual(payload["root"]["type"], "box")
        self.assertEqual(payload["root"]["bg"], "#20202080")
        self.assertEqual(
            [child["text"] for child in payload["root"]["children"]],
            ["Ilan, 15 minutes used!", "45 minutes remaining today."],
        )
        self.assertTrue(
            all(
                child["type"] == "text"
                and child["size"] == 30
                and child["x"] == 24
                for child in payload["root"]["children"]
            )
        )
        self.assertEqual(
            [child["y"] for child in payload["root"]["children"]],
            [25, 25 + notifier.LINE_HEIGHT],
        )

    def test_long_tizen_message_wraps_and_expands_box_to_fit(self):
        message = " ".join(["a longer announcement"] * 40)
        payload = notifier.build_notification_payload(message)
        lines = [child["text"] for child in payload["root"]["children"]]

        self.assertGreater(payload["h"], 120)
        self.assertGreater(payload["w"], 650)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all("\n" not in line for line in lines))
        self.assertEqual(" ".join(lines).split(), message.split())
        self.assertLessEqual(
            payload["root"]["children"][0]["w"],
            notifier.MAX_BOX_WIDTH - 2 * notifier.PADDING_X,
        )

    def test_long_unbroken_tizen_message_is_split_without_losing_characters(self):
        message = "x" * 240
        payload = notifier.build_notification_payload(message)
        lines = [child["text"] for child in payload["root"]["children"]]

        self.assertGreater(len(lines), 1)
        self.assertEqual("".join(lines), message)
        self.assertTrue(
            all(
                notifier.estimate_text_width(line)
                <= notifier.MAX_BOX_WIDTH - 2 * notifier.PADDING_X
                for line in lines
            )
        )

    def test_tizen_message_exceeding_limit_is_rejected_not_truncated(self):
        with self.assertRaisesRegex(ValueError, "maximum is 1000"):
            notifier.build_notification_payload("x" * 1001)

    def test_notifier_connection_refused_explains_service_is_not_listening(self):
        token_path = Path(self.temp_dir.name) / "token"
        token_path.write_text("test-token")
        connection_refused = URLError(
            ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
        )
        with (
            patch.object(notifier, "TOKEN_PATH", token_path),
            patch.object(notifier, "urlopen", side_effect=connection_refused),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "Tizen Notificator is not listening on port 9123"
            ):
                notifier.send_notification("Test message")

    def test_power_check_reports_tv_off_from_live_status(self):
        response = FakeResponse(b'{"device": {"PowerState": "STANDBY"}}')
        with patch.object(notifier, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "Samsung TV is off"):
                notifier.check_tv_power()

    def test_power_check_allows_tv_reported_on(self):
        response = FakeResponse(b'{"device": {"PowerState": "ON"}}')
        with patch.object(notifier, "urlopen", return_value=response):
            self.assertIsNone(notifier.check_tv_power())

    def test_power_check_uses_fresh_off_sample_if_tv_api_is_unreachable(self):
        database = Path(self.temp_dir.name) / "power.db"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "CREATE TABLE tv_app_poll_minute "
                "(minute_start INTEGER, tv_power TEXT)"
            )
            connection.execute(
                "INSERT INTO tv_app_poll_minute VALUES (?, 'off')",
                (int(time.time()) - 20,),
            )

        with (
            patch.object(notifier, "DB_PATH", database),
            patch.object(notifier, "urlopen", side_effect=TimeoutError("timeout")),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "off according to its latest monitor sample"
            ):
                notifier.check_tv_power()

    def test_power_check_does_not_call_unreachable_tv_off(self):
        database = Path(self.temp_dir.name) / "power.db"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "CREATE TABLE tv_app_poll_minute "
                "(minute_start INTEGER, tv_power TEXT)"
            )
            connection.execute(
                "INSERT INTO tv_app_poll_minute VALUES (?, 'unknown')",
                (int(time.time()) - 20,),
            )

        with (
            patch.object(notifier, "DB_PATH", database),
            patch.object(notifier, "urlopen", side_effect=TimeoutError("timeout")),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "status is unavailable; it may be off or disconnected"
            ) as raised:
                notifier.check_tv_power()

        self.assertNotIn("is off according", str(raised.exception))

    def test_power_check_does_not_trust_a_stale_off_sample(self):
        database = Path(self.temp_dir.name) / "power.db"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "CREATE TABLE tv_app_poll_minute "
                "(minute_start INTEGER, tv_power TEXT)"
            )
            connection.execute(
                "INSERT INTO tv_app_poll_minute VALUES (?, 'off')",
                (int(time.time()) - notifier.POWER_SAMPLE_MAX_AGE_SECONDS - 60,),
            )

        with (
            patch.object(notifier, "DB_PATH", database),
            patch.object(notifier, "urlopen", side_effect=TimeoutError("timeout")),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "status is unavailable; it may be off or disconnected"
            ):
                notifier.check_tv_power()

    def test_cli_returns_a_clear_off_message(self):
        stderr = io.StringIO()
        with (
            patch.object(notifier.sys, "argv", ["samsung_tv_notify.py", "Hello"]),
            patch.object(
                notifier,
                "check_tv_power",
                side_effect=RuntimeError("Samsung TV is off. Turn it on and retry."),
            ),
            redirect_stderr(stderr),
        ):
            result = notifier.main()

        self.assertEqual(result, 1)
        self.assertIn("Samsung TV is off", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
