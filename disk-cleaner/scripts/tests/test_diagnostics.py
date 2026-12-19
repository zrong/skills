import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from disk_cleaner.diagnostics import inspect


class Diagnostics(unittest.TestCase):
    def setUp(self):
        base = Path.cwd() / "outputs/tmp/diagnostics"
        base.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_files(self):
        for name, kind in (
            ("x.raw", "virtual_disk"),
            ("x.sqlite-wal", "database"),
            ("x.app", "application"),
        ):
            obj = self.root / name
            obj.touch()
            self.assertEqual(inspect(obj)["kind"], kind)
        (self.root / "uv.lock").touch()
        (self.root / ".venv").mkdir()
        self.assertTrue(inspect(self.root / ".venv")["dependencies"][0]["locked"])
        (self.root / "link").symlink_to(self.root / ".venv")
        with self.assertRaises(ValueError):
            inspect(self.root / "link")

    def test_repository(self):
        def git(*args):
            subprocess.run(
                ["/usr/bin/git", "-C", str(self.root), *args],
                check=True,
                env={
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "PATH": "/usr/bin:/bin",
                },
                capture_output=True,
            )

        git("init", "-q")
        (self.root / "source").write_text("data")
        git("add", "source")
        (self.root / "other").touch()
        data = inspect(self.root)["git"]
        self.assertEqual(
            (data["tracked"], data["untracked"], data["worktrees"]), (1, 1, 1)
        )
        self.assertEqual(data["upstream"], "无上游")
        git("config", "filter.test.clean", "false")
        self.assertTrue(inspect(self.root)["git"]["filters_skipped"])
