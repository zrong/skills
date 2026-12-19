"""进程测试全部模拟，禁止向真实进程发送信号。"""

import unittest
from unittest.mock import patch
from disk_cleaner import processes as p


class AuditTests(unittest.TestCase):
    def test_lsof_parsing(self):
        with patch.object(p, "_lsof", return_value="p11\ncnode\nn127.0.0.1:9999\n"):
            self.assertEqual(p._listeners(), {11: {"127.0.0.1:9999"}})
        with patch.object(
            p, "_lsof", return_value="p11\nf2\nD1\ns100\ni4\np12\nf3\nD1\ns100\ni4"
        ):
            self.assertEqual(p._deleted(), [{"logical_bytes": 100, "pids": [11, 12]}])

    def test_protection(self):
        row = {"fingerprint": "valid", "kind": "spine", "pid": 7654321, "ppid": 10}
        listeners = {row["pid"]: {"127.0.0.1:9999"}}
        with (
            patch.object(p.sys, "platform", "darwin"),
            patch.object(p.os, "geteuid", return_value=501),
            patch.object(p.os, "kill") as kill,
            patch.object(p.time, "sleep"),
            patch.object(p, "_deleted", return_value=[]),
            patch.object(p, "_identity", return_value=row),
            patch.object(p, "_listeners", return_value=listeners) as ports,
            patch.object(p, "_labels", return_value={}) as labels,
        ):
            self.assertEqual(p.stop(row["pid"], "valid")["status"], "dry_run")
            with self.assertRaises(ValueError):
                p.stop(row["pid"], "stale", True)
            labels.return_value = {row["pid"]: "local.preview"}
            with self.assertRaises(ValueError):
                p.stop(row["pid"], "valid", True)
            labels.return_value = {}
            row["kind"] = "other"
            with self.assertRaises(ValueError):
                p.stop(row["pid"], "valid", True)
            kill.assert_not_called()
            row["kind"] = "spine"
            ports.side_effect = [listeners, {}, {}]
            self.assertTrue(p.stop(row["pid"], "valid", True)["verified"])
            kill.assert_called_once_with(row["pid"], p.signal.SIGTERM)
