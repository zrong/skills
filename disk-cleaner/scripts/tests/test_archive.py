"""隔离目录内验证归档、恢复与只读远端接口。"""

import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from disk_cleaner import archive as a
from disk_cleaner import remote


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = Path.cwd() / "outputs/tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=tmp)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.src = self.base / "原始 文件"
        self.src.mkdir()
        self.item = self.src / "file"
        self.item.write_bytes(b"test")
        self.dest = self.base / "backup"
        self.data = self.base / "data"

    def run_archive(self, **opts):
        return a.archive(self.data, self.src, self.dest, confirm=True, **opts)[
            "archive_id"
        ]

    def test_proof_bound_to_plan(self):
        from disk_cleaner import safety

        state = self.base / "state"
        aid = self.run_archive()
        plan = safety.plan(
            state,
            [dict(path=str(self.src), risk="high", archive_id=aid, action="purge")],
            archive_data=self.data,
        )
        self.assertTrue(plan["items"], plan)
        (self.dest / "payload/file").write_bytes(b"fake")
        result = safety.execute(
            state,
            plan["plan_id"],
            "A",
            confirm=True,
            dry_run=False,
            archive_data=self.data,
        )
        self.assertEqual(result["results"][0]["status"], "skipped")
        self.assertTrue(self.item.exists())

    def test_private_rules_for_copy_and_restore(self):
        with self.assertRaises(ValueError):
            self.run_archive(rules=[dict(pattern="*/原始 文件/file", action="protect")])
        self.assertFalse(self.dest.exists())
        aid = self.run_archive()
        with self.assertRaises(ValueError):
            a.restore(
                self.data,
                aid,
                self.base / "restored",
                confirm=True,
                rules=[dict(pattern="*/restored/file", action="ignore")],
            )
        self.assertFalse((self.base / "restored").exists())

    def test_resume_verify_restore(self):
        a.archive(self.data, self.src, self.dest)
        self.assertFalse(self.dest.exists())
        original = a._publish

        def interrupt(src, dst):
            if dst == self.dest:
                raise OSError
            original(src, dst)

        with patch.object(a, "_publish", interrupt), self.assertRaises(OSError):
            self.run_archive()
        with patch.object(a.shutil, "copy2", side_effect=AssertionError):
            aid = self.run_archive()
        self.assertTrue(self.item.exists())
        self.assertEqual(self.run_archive(), aid)
        self.assertEqual(a.verify(self.data, aid)["status"], "ok")
        dest = self.base / "restored"
        a.restore(self.data, aid, dest, confirm=True)
        self.assertEqual((dest / "file").read_bytes(), b"test")
        with self.assertRaises(ValueError):
            a.restore(self.data, aid, dest, confirm=True)
        (self.dest / "payload/file").write_bytes(b"xxxx")
        self.assertEqual(a.verify(self.data, aid)["status"], "failed")
        with self.assertRaises(ValueError):
            a.restore(self.data, aid, self.base / "other", confirm=True)

    def test_protected_paths(self):
        secret = self.src / ".SSH"
        secret.mkdir()
        (secret / "key").write_bytes(b"fixture")
        with self.assertRaises(ValueError):
            self.run_archive()
        with self.assertRaises(ValueError):
            a.archive(self.data, secret / "key", self.dest, confirm=True)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.data.exists())

    def test_restore_protected_and_manifest_escape(self):
        with self.assertRaises(ValueError):
            self.run_archive(protected=[self.item])
        aid = self.run_archive()
        for name in ("LaunchAgents", ".env.local", ".ssh", "credential.pem"):
            with self.assertRaises(ValueError):
                a.restore(self.data, aid, self.base / name, confirm=True)
        blocked = self.base / "restored"
        with self.assertRaises(ValueError):
            a.restore(
                self.data, aid, blocked, protected=[blocked / "file"], confirm=True
            )
        with self.assertRaises(ValueError):
            a._copy(self.src, blocked, {"../escape": {}}, "L2")
        self.assertFalse(blocked.exists())

    def test_source_changed(self):
        original = a._copy

        def change(*args):
            self.item.write_bytes(b"changed")
            original(*args)

        with patch.object(a, "_copy", change), self.assertRaises(ValueError):
            self.run_archive()
        self.assertFalse(self.dest.exists())
        self.assertTrue(self.item.exists())

    def test_refuse_link_and_wrong_disk(self):
        with self.assertRaises(ValueError):
            self.run_archive(disk_id="wrong")
        (self.src / "escape").symlink_to(self.base)
        with self.assertRaises(ValueError):
            self.run_archive()
        self.assertFalse(self.dest.exists())

    @unittest.skipUnless(sys.platform == "darwin", "仅 macOS")
    def test_xattr(self):
        subprocess.check_call(
            ["/usr/bin/xattr", "-w", "test.meta", "ok", str(self.item)]
        )
        aid = self.run_archive(level="L3")
        self.assertEqual(a.verify(self.data, aid)["status"], "ok")
        subprocess.check_call(
            ["/usr/bin/xattr", "-d", "test.meta", str(self.dest / "payload/file")]
        )
        self.assertEqual(a.verify(self.data, aid)["status"], "failed")

    def test_remote(self):
        for provider in ("filebrowser", "object-storage"):

            def fetch(cmd, **kw):
                self.assertIn("--non-interactive", cmd)
                path = (
                    cmd[cmd.index("--output") + 1]
                    if "--output" in cmd
                    else cmd[cmd.index("--source") - 1]
                )
                Path(path).write_bytes(b"test")

            with (
                patch.object(remote, "find_skill_scripts", return_value=self.base),
                patch.object(remote.subprocess, "run", side_effect=fetch),
            ):
                self.assertTrue(
                    remote.verify_remote(
                        self.item, provider, "test", "key", confirm=True
                    )["match"]
                )
