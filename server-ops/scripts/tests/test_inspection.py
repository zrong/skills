import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from server_core import _inspect_worker as worker
from server_core.inspection import inspect_files


class BatchTest(unittest.TestCase):
    def test_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            name = "子目录/a ' $(test).mp4"
            (root / name).parent.mkdir()
            (root / name).write_bytes(b"clip")
            (root / "empty").touch()
            (root / "link").symlink_to(root / name)
            (root / "nested").symlink_to(root)
            paths = [name, "empty", "link", "nested/empty", "missing", "子目录"]
            server = Mock(host={"platform": "nas"})

            def run(command, *, data, timeout):
                self.assertNotIn(name, str(command))
                self.assertEqual(timeout, 300)
                compile(command[-1], "<worker>", "exec")
                return json.dumps(worker.inspect_batch(json.loads(data))).encode()

            server.run.side_effect = run
            with patch.object(worker, "mount_id", side_effect=[5, 4] + [5] * 20):
                result = inspect_files(
                    server, root=str(root), mount=str(root), paths=paths
                )
            server.run.assert_called_once()
            self.assertFalse(result["complete"])
            rows = result["items"]
            self.assertEqual(rows[0]["sha256"], hashlib.sha256(b"clip").hexdigest())
            self.assertEqual(rows[1]["size_bytes"], 0)
            for item in rows[2:]:
                self.assertEqual(item["status"], "error")
                self.assertNotIn("sha256", item)

    def test_invalid_paths_and_response(self):
        server = Mock(host={"platform": "linux"})
        for name in ("", "../outside", ".", "/abs", "a//b", "a/../b", "a\\b"):
            with self.assertRaises(ValueError):
                inspect_files(server, root="/mnt/root", mount="/mnt", paths=[name])
        server.run.assert_not_called()
        server.run.return_value = b'{"items":[],"free_bytes":0}'
        with self.assertRaises(ValueError):
            inspect_files(server, root="/mnt/root", mount="/mnt", paths=["x"])

    def test_mount_and_race(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with (
                patch.object(worker, "mount_id", return_value=2),
                self.assertRaises(ValueError),
            ):
                worker.inspect_batch(dict(mount=str(root), root=str(root), paths=[]))
            (root / "a").write_bytes(b"x")
            fd = os.open(root, os.O_RDONLY)
            self.addCleanup(os.close, fd)
            with (
                patch.object(worker, "mount_id", return_value=3),
                self.assertRaises(ValueError),
            ):
                worker.inspect_file(fd, "a", 2)
            with (
                patch.object(worker, "mount_id", return_value=2),
                patch.object(worker, "identity", side_effect=[(1, 2, 1), (1, 3, 1)]),
            ):
                self.assertEqual(worker.inspect_file(fd, "a", 2), {"status": "changed"})

    def test_duration_same_descriptor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "sample.mp4").write_bytes(b"video")
            fd = os.open(root, os.O_RDONLY)
            self.addCleanup(os.close, fd)
            with (
                patch.object(worker, "mount_id", return_value=3),
                patch.object(
                    worker.subprocess, "check_output", return_value=b"1.234567\n"
                ) as probe,
            ):
                item = worker.inspect_file(fd, "sample.mp4", 3, True)
                self.assertEqual(item["duration_seconds"], "1.234567")
                argv = probe.call_args.args[0]
                self.assertEqual(argv[argv.index("-protocol_whitelist") + 1], "file")
                self.assertEqual(
                    argv[-1], "/proc/self/fd/%d" % probe.call_args.kwargs["pass_fds"][0]
                )
                probe.return_value = b"NaN"
                with self.assertRaises(ValueError):
                    worker.inspect_file(fd, "sample.mp4", 3, True)

    def test_duration_validation(self):
        server = Mock(host={"platform": "nas"})
        with self.assertRaises(ValueError):
            inspect_files(
                server,
                root="/mnt/root",
                mount="/mnt",
                paths=["file.txt"],
                duration=True,
            )
        server.run.assert_not_called()
