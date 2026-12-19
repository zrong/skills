"""扫描、哈希与安全边界的隔离回归。"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from disk_cleaner.scanner import scan, disk, Walk, _locked_scan
from disk_cleaner.duplicates import duplicates


@unittest.skipUnless(os.name == "posix", "只测已实现的文件系统接口")
class ScanningTest(unittest.TestCase):
    def setUp(self):
        output = Path.cwd() / "outputs/tmp/disk-cleaner"
        output.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=output)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "root"
        self.root.mkdir()
        self.cache = self.root.parent / "cache"

    def test_identity_and_allocation(self):
        f = self.root / "测试\n name"
        f.write_bytes(b"x")
        os.link(f, self.root / "hard")
        (self.root / "loop").symlink_to(self.root)
        with (self.root / "sparse").open("wb") as fp:
            fp.truncate(10**8)
        info = scan(self.root, "full", self.cache, large_bytes=1)
        self.assertEqual(info["files"], 2)
        self.assertEqual(info["hardlinks"], 1)
        self.assertEqual(info["directories"][0]["size_bytes"], 10**8 + 1)
        self.assertEqual(
            info["directories"][0]["allocated_bytes"],
            sum(x["allocated_bytes"] for x in info["large_files"]),
        )
        self.assertEqual(info["disk"]["disk_id"], disk(self.root)["disk_id"])

    def test_filters_and_errors(self):
        for name in (
            "Library/Mobile Documents",
            "Library/CloudStorage",
            "hidden",
            "restricted",
            "ok",
        ):
            p = self.root / name
            p.mkdir(parents=True)
            (p / "sample").touch()
        original = os.open

        def deny(path, *args, **kwargs):
            if path == "restricted":
                raise PermissionError("模拟权限拒绝")
            return original(path, *args, **kwargs)

        with patch("os.open", deny):
            result = scan(self.root, "full", self.cache, exclude=["*/hidden"])
        self.assertEqual(result["files"], 1)
        self.assertEqual(result["error_count"], 1)
        self.assertEqual(result["skipped_count"], 3)
        self.assertFalse(result["complete"])

    def test_resuming_and_fresh_full_scan(self):
        p = self.root / "a/b/c/d/e"
        p.mkdir(parents=True)
        for i in range(1000):
            (p / str(i)).touch()
        scan(self.root, "full", self.cache)
        (p / "new").touch()
        info = scan(self.root, "incremental", self.cache)
        self.assertEqual(info["reused_subtrees"], 1)
        self.assertFalse(info["complete"])
        self.assertEqual(scan(self.root, "full", self.cache)["files"], 1001)

    def test_emergency_and_lock(self):
        scan(self.root, "emergency", self.cache)
        self.assertFalse(self.cache.exists())
        with _locked_scan(
            Walk(self.root, self.cache), self.cache, {}, disk(self.root), True
        ):
            with self.assertRaises(ValueError):
                scan(self.root, "quick", self.cache)

    def test_hash_cache_and_disambiguation(self):
        for i in range(4):
            (self.root / str(i)).write_bytes(b"x" * 500000)
        os.link(self.root / "3", self.root / "linked")
        with (self.root / "2").open("r+b") as fp:
            fp.seek(120000)
            fp.write(b"y")

        def run():
            return duplicates(self.root, self.cache, min_bytes=1)

        first = run()
        self.assertEqual(
            first["groups"][0]["paths"], [str(self.root / "0"), str(self.root / "1")]
        )
        self.assertGreater(run()["cache_hits"], 0)
        (self.root / "0").write_bytes(b"y" * 500000)
        self.assertFalse(run()["groups"])

    def test_reuse_deeper_subtree_without_double_counting_hardlinks(self):
        branch = self.root / "a/b/c/d"
        payload = branch / "e/f"
        payload.mkdir(parents=True)
        (branch / "original").write_bytes(b"abc")
        os.link(branch / "original", branch / "link")
        for i in range(500):
            (payload / str(i)).touch()
        full = scan(self.root, "full", self.cache)
        partial = scan(self.root, "incremental", self.cache)
        self.assertEqual(partial["files"], full["files"])
        self.assertEqual(partial["live_files"], 1)
        self.assertEqual(partial["cached_files"], 500)
        self.assertEqual(partial["reused_paths"], [str(payload)])
        self.assertEqual(partial["hardlinks"], 1)
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["directories_seen"], full["directories_seen"])
        (payload / "additional").touch()
        changed = scan(self.root, "incremental", self.cache)
        self.assertEqual(changed["live_files"], 502)
        self.assertEqual(changed["cached_files"], 0)
        timed = scan(self.root, "incremental", self.cache, timeout=1e-9)
        self.assertTrue(timed["timed_out"])
        self.assertFalse(timed["complete"])
