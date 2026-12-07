import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import samsung_tv_notifier_watchdog as watchdog


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self):
        return self.body


class NotifierWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.state_path = Path(self.temp_dir.name) / "watchdog-state.json"
        self.state_patch = patch.object(watchdog, "STATE_PATH", self.state_path)
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.logging_patch = patch.object(watchdog, "logging")
        self.logging_patch.start()
        self.addCleanup(self.logging_patch.stop)

    def test_healthy_notifier_does_not_launch(self):
        with (
            patch.object(watchdog, "check_health", return_value=(True, None)),
            patch.object(watchdog, "get_tv_power_state") as get_power,
            patch.object(watchdog, "launch_notifier") as launch,
        ):
            result = watchdog.run_once(now=1000)

        self.assertEqual(result, "healthy")
        get_power.assert_not_called()
        launch.assert_not_called()
        self.assertFalse(self.state_path.exists())

    def test_tv_off_skips_launch(self):
        with (
            patch.object(watchdog, "check_health", return_value=(False, "refused")),
            patch.object(watchdog, "get_tv_power_state", return_value="off"),
            patch.object(watchdog, "launch_notifier") as launch,
        ):
            result = watchdog.run_once(now=1000)

        self.assertEqual(result, "tv_off")
        launch.assert_not_called()
        self.assertEqual(
            json.loads(self.state_path.read_text())["blocked_condition"],
            "tv_off",
        )

    def test_unreachable_tv_skips_launch(self):
        with (
            patch.object(watchdog, "check_health", return_value=(False, "refused")),
            patch.object(
                watchdog,
                "get_tv_power_state",
                side_effect=URLError("TV unreachable"),
            ),
            patch.object(watchdog, "launch_notifier") as launch,
        ):
            result = watchdog.run_once(now=1000)

        self.assertEqual(result, "tv_power_unavailable")
        launch.assert_not_called()

    def test_on_tv_launches_and_verifies_recovery(self):
        with (
            patch.object(
                watchdog,
                "check_health",
                side_effect=[(False, "refused"), (True, None)],
            ),
            patch.object(watchdog, "get_tv_power_state", return_value="on"),
            patch.object(watchdog, "launch_notifier") as launch,
        ):
            result = watchdog.run_once(now=1000)

        self.assertEqual(result, "recovered")
        launch.assert_called_once()
        self.assertEqual(
            json.loads(self.state_path.read_text()),
            {
                "unhealthy_since": None,
                "last_launch_attempt": 1000,
                "blocked_condition": None,
            },
        )

    def test_launch_uses_tizen_application_rest_endpoint(self):
        with patch.object(
            watchdog, "urlopen", return_value=FakeResponse(b"true")
        ) as urlopen:
            watchdog.launch_notifier()

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, watchdog.LAUNCH_URL)
        self.assertEqual(request.get_method(), "POST")

    def test_failed_launch_is_throttled_by_cooldown(self):
        with (
            patch.object(watchdog, "check_health", return_value=(False, "refused")),
            patch.object(watchdog, "get_tv_power_state", return_value="on"),
            patch.object(
                watchdog, "launch_notifier", side_effect=RuntimeError("failed")
            ) as launch,
        ):
            self.assertEqual(watchdog.run_once(now=1000), "launch_failed")
            self.assertEqual(
                watchdog.run_once(now=1000 + 60),
                "cooldown",
            )

        launch.assert_called_once()
        self.assertEqual(
            json.loads(self.state_path.read_text())["last_launch_attempt"],
            1000,
        )


if __name__ == "__main__":
    unittest.main()
