"""使用虚构部署验证清单、实例和上游边界，不连接网络。"""

import json
import subprocess
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import Mock, patch

from server_core import Server
from server_core.compose_release import check_cli, inspect_release, latest_release

IMAGE = "example/demo"
REPO = "example/project"
BASE = "https://github.com/example/project/releases/tag/v"


def fixture(version="v1.9.0", tag="latest"):
    return "\n".join(
        [
            IMAGE + ":" + tag,
            "/srv/app/site",
            "demo",
            IMAGE + ":" + tag,
            "sha256:" + "a" * 64,
            "running",
            "none",
            version,
        ]
    ).encode()


class ReleaseChecks(unittest.TestCase):
    def setUp(self):
        self.node = Server.from_inventory(
            {"hosts": {"demo": {"connections": {"default": {"ssh": "demo"}}}}}, "demo"
        )

    def run_check(self, data, *options, latest="1.10.0"):
        output = StringIO()
        with (
            patch.object(Server, "from_inventory", return_value=self.node) as resolve,
            patch.object(self.node, "script", return_value=data) as script,
            patch(
                "subprocess.run", return_value=Mock(stdout=(BASE + latest).encode())
            ) as curl,
            redirect_stdout(output),
        ):
            code = check_cli(
                service="demo",
                image=IMAGE,
                repo=REPO,
                argv=[
                    "--host",
                    "demo",
                    "--inventory",
                    "private.toml",
                    "--stack",
                    "site",
                    "--non-interactive",
                    *options,
                ],
            )
        resolve.assert_called_once_with("private.toml", "demo", "default")
        self.assertNotIn("private.toml", output.getvalue())
        return code, json.loads(output.getvalue()), script, curl

    def test_numeric_comparison_and_read_only(self):
        for latest, status in [
            ("1.10.0", "update_available"),
            ("1.9.0", "up_to_date"),
            ("1.0.0", "ahead"),
        ]:
            code, result, script, curl = self.run_check(fixture(), latest=latest)
            self.assertEqual((code, result["status"]), (0, status))
            self.assertTrue(result["floating"])
            self.assertEqual(result["current"], "1.9.0")
            self.assertIn("directory=/srv/app/site", script.call_args.args[0])
            self.assertNotRegex(
                script.call_args.args[0], r"\b(pull|up|restart|stop|exec)\b"
            )
            self.assertEqual(
                curl.call_args.args[0][-1],
                "https://github.com/example/project/releases/latest",
            )

    def test_current_only(self):
        code, report, _, curl = self.run_check(fixture(), "--current-only")
        self.assertEqual((code, report["status"]), (0, "current_only"))
        self.assertNotIn("latest", report)
        curl.assert_not_called()

    def test_stable_suffix_and_health(self):
        data = fixture("v1.9.0-stable", "1.9.0-stable").replace(b"none", b"healthy")
        with patch.object(self.node, "script", return_value=data):
            result = inspect_release(self.node, "site", "demo", IMAGE, "-stable")
            self.assertFalse(result["floating"])
            self.assertEqual(result["health"], "healthy")

    def test_unsafe_inputs_before_ssh(self):
        for stack, service in (
            ("../other", "demo"),
            ("/abs", "demo"),
            ("site", "-v"),
            ("site", "demo;id"),
        ):
            with (
                patch.object(self.node, "script") as script,
                self.assertRaises(ValueError),
            ):
                inspect_release(self.node, stack, service, IMAGE, "")
            script.assert_not_called()

    def test_reject_drift_unhealthy_and_private_text(self):
        for data in (
            b"private-text",
            fixture("bad"),
            fixture(tag="1.2.3"),
            fixture().replace(b"latest", b"stable", 1),
            fixture().replace(b"/site", b"/other"),
            fixture().replace(b"none", b"unhealthy"),
            fixture().replace(b"running", b"exited"),
            fixture().replace(b"example/", b"other/"),
            fixture().replace(b"\ndemo\n", b"\nprivate-text\n"),
        ):
            code, report, _, curl = self.run_check(data)
            self.assertEqual(
                (code, report), (1, {"status": "error", "stage": "instance"})
            )
            curl.assert_not_called()

    def test_untrusted_release(self):
        for location in (
            "https://example.org/tag/v9.1.1",
            BASE + "1.0.1-beta",
            BASE + "v1.0.1",
        ):
            with (
                patch("subprocess.run", return_value=Mock(stdout=location.encode())),
                self.assertRaises(ValueError),
            ):
                latest_release(REPO, "")
        code, report, _, _ = self.run_check(fixture(), latest="unexpected-private-text")
        self.assertEqual((code, report["stage"]), (1, "upstream"))
        self.assertNotIn("unexpected-private-text", str(report))
        self.assertNotIn("latest", report)

    def test_timeout(self):
        with patch.object(
            Server, "from_inventory", side_effect=subprocess.TimeoutExpired("secret", 1)
        ):
            out = StringIO()
            with redirect_stdout(out):
                code = check_cli(
                    service="demo",
                    image=IMAGE,
                    repo=REPO,
                    argv=["--inventory", "bad", "--host", "demo", "--stack", "site"],
                )
            self.assertEqual(code, 1)
            self.assertEqual(
                json.loads(out.getvalue()), {"status": "error", "stage": "inventory"}
            )

    def test_two_part_versions_are_opt_in(self):
        from server_core.compose_release import compare_release

        self.assertEqual(
            compare_release("10.9", "10.10", short=True), "update_available"
        )
        self.assertEqual(compare_release("10.10", "10.10.0", short=True), "up_to_date")
        with self.assertRaises(ValueError):
            compare_release("10.9", "10.10")

    def test_pair_requires_matching_versions(self):
        for version, expected in (("1.9.0", 0), ("1.8.0", 1)):
            paired = fixture(version, "release").replace(
                b"example/demo", b"example/worker"
            )
            paired = paired.replace(b"\ndemo\n", b"\nworker\n")
            output = StringIO()
            with (
                patch.object(Server, "from_inventory", return_value=self.node),
                patch.object(
                    self.node, "script", side_effect=[fixture(tag="release"), paired]
                ),
                redirect_stdout(output),
            ):
                code = check_cli(
                    service="demo",
                    image=IMAGE,
                    repo=REPO,
                    channels=("release",),
                    companion=("worker", "example/worker"),
                    argv=[
                        "--inventory",
                        "private.toml",
                        "--host",
                        "demo",
                        "--stack",
                        "site",
                        "--current-only",
                    ],
                )
            self.assertEqual(code, expected)
            report = json.loads(output.getvalue())
            self.assertEqual(report["companion"]["current"], version)
            if expected:
                self.assertEqual(report["stage"], "companion")
