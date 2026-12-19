"""只在当前工作目录专用测试树内制造和清理样本。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import patch

from disk_cleaner import safety


class SafetyTest(unittest.TestCase):
    def setUp(self):
        base = Path.cwd() / "outputs/tmp/disk-safety-tests"
        base.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=base)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / "state"
        self.folder = self.root / "可清理 目录"
        self.folder.mkdir()
        self.file = self.folder / "特殊\n文件"
        self.file.write_bytes(b"test")
        self.candidate = dict(
            path=self.folder, action="purge", risk="low", provider="test"
        )

    def make(self, **options):
        return safety.plan(self.state, [self.candidate], **options)

    def apply(self, data, **options):
        return safety.execute(
            self.state, data["plan_id"], "A", dry_run=False, confirm=True, **options
        )

    def test_identity_and_authorization(self):
        data = self.make()
        with self.assertRaises(ValueError):
            safety.execute(self.state, data["plan_id"], "A", dry_run=False)
        with self.assertRaises(ValueError):
            safety.execute(self.state, data["plan_id"], "X")
        result = safety.execute(self.state, data["plan_id"], "A", details=True)
        self.assertEqual(result["results"][0]["status"], "verified", result)
        self.assertTrue(self.file.exists())
        result = self.apply(data)
        self.assertEqual(result["status"], "completed", result)
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.apply(data)["results"][0]["status"], "skipped")

    def test_inode_and_new_file(self):
        data = self.make()
        (self.folder / "extra").touch()
        self.assertEqual(self.apply(data)["status"], "partial")
        data = self.make()
        replacement = self.root / "replacement"
        replacement.write_text("test")
        replacement.replace(self.file)
        self.assertEqual(self.apply(data)["status"], "partial")
        self.assertTrue(self.file.exists())

    def test_reject_aliases_and_private_files(self):
        link = self.folder / "alias"
        link.symlink_to(self.root)
        self.assertFalse(self.make()["items"])
        link.unlink()
        os.link(self.file, link)
        self.assertFalse(self.make()["items"])
        link.unlink()
        (self.folder / ".git").mkdir()
        self.assertFalse(self.make()["items"])

    def test_occupied(self):
        data = self.make()
        with self.file.open():
            self.assertEqual(self.apply(data)["status"], "partial")
        self.assertTrue(self.file.exists())

    def test_protection_and_expiry(self):
        data = self.make()
        self.assertEqual(self.apply(data, protected=[self.file])["status"], "partial")
        with self.assertRaises(ValueError):
            self.apply(data, rules_digest="changed")
        with patch.object(safety.time, "time", return_value=data["expires"] + 1):
            with self.assertRaises(ValueError):
                self.apply(data)
        with safety.lock(self.state):
            with self.assertRaises(BlockingIOError):
                self.apply(data)
        (self.state / "plans" / data["plan_id"]).write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.apply(data)
        self.assertTrue(self.file.exists())

    def test_last_copy(self):
        keep = self.root / "keep"
        keep.write_bytes(self.file.read_bytes())
        self.candidate.update(path=self.file, provider="duplicates", keep=keep)
        data = self.make()
        with self.assertRaises(ValueError):
            safety.plan(self.state, [self.candidate, dict(path=keep, action="purge")])
        keep.write_text("gone")
        self.assertEqual(self.apply(data)["status"], "partial")
        self.assertTrue(self.file.exists())

    def test_interruption_after_partial_removal(self):
        data = self.make()

        def interrupt(*_):
            self.file.unlink()
            raise KeyboardInterrupt

        with (
            patch.object(safety, "_apply", interrupt),
            patch.object(safety, "_check_busy"),
        ):
            with self.assertRaises(KeyboardInterrupt):
                self.apply(data)
        self.assertTrue(self.apply(data)["results"][0]["check_interruption"])
        self.assertTrue(self.folder.exists())

    def test_all_excludes_high(self):
        self.candidate.update(risk="high")
        data = self.make()
        result = safety.execute(
            self.state, data["plan_id"], "all", dry_run=False, confirm=True
        )
        self.assertFalse(result["results"])
        self.assertTrue(self.file.exists())

    def test_inventory_limit_and_nested_protection(self):
        with patch.object(safety, "_MAX_RECORDS", 1):
            self.assertFalse(self.make()["items"])
        rules = [{"pattern": "**/特殊*", "action": "protect"}]
        self.assertFalse(self.make(rules=rules)["items"])

    def test_git_ignored_tracked_content_and_worktree(self):
        import subprocess

        def git(*args):
            subprocess.run(
                ["/usr/bin/git", "-C", str(self.root), *args],
                check=True,
                capture_output=True,
            )

        git("init", "-q")
        self.assertFalse(self.make()["items"])
        (self.root / ".gitignore").write_text("*/\n")
        self.assertTrue(self.make()["items"])
        git("add", "-f", str(self.file))
        self.assertFalse(self.make()["items"])
        git("rm", "--cached", "-f", str(self.file))
        (self.folder / ".git").write_text("gitdir: local")
        self.assertFalse(self.make()["items"])

    def test_recheck_after_initial_verify(self):
        data = self.make()
        with patch.object(
            safety, "_check_busy", side_effect=lambda _: self.file.write_text("new")
        ):
            self.assertEqual(self.apply(data)["status"], "partial")
        self.assertEqual(self.file.read_text(), "new")

    def test_open_file_without_parent_fd(self):
        self.candidate["path"] = self.file
        data = self.make()
        with self.file.open():
            self.assertEqual(self.apply(data)["status"], "partial")
        self.assertTrue(self.file.exists())

    def test_sensitive_ancestor(self):
        target = self.root / ".env.local" / "data"
        target.parent.mkdir()
        target.touch()
        self.candidate["path"] = target
        self.assertFalse(self.make()["items"])

    def test_case_and_canonical_protection(self):
        child = self.folder / "CAFE\u0301"
        child.touch()
        self.assertFalse(
            self.make(rules=[{"pattern": "**/café", "action": "protect"}])["items"]
        )
        self.assertFalse(self.make(protected=[self.folder / "café"])["items"])

    def test_linked_plan_and_log(self):
        data = self.make()
        path = self.state / "plans" / data["plan_id"]
        log = path.with_suffix(".jsonl")
        log.symlink_to(self.file)
        with self.assertRaises(OSError):
            self.apply(data)
        log.unlink()
        backup = self.root / "other"
        path.rename(backup)
        path.symlink_to(backup)
        with self.assertRaises(OSError):
            safety.read_plan(self.state, data["plan_id"])
        self.assertTrue(self.file.exists())
