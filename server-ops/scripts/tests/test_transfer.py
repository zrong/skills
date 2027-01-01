from pathlib import Path
import hashlib
import tempfile
import unittest
from unittest.mock import Mock
from server_core import Server
from server_core.tls import compare


class Verification(unittest.TestCase):
    def test_download_verify_first(self):
        s = Server.direct("demo")
        s.run = Mock(return_value=b"data")
        s.sha256 = Mock(return_value="wrong")
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "file"
            dest.write_bytes(b"old")
            with self.assertRaises(ValueError):
                s.download("/file", dest, apply=True)
            self.assertEqual(dest.read_bytes(), b"old")
            s.sha256.return_value = hashlib.sha256(b"data").hexdigest()
            s.download("/file", dest, apply=True)
            self.assertEqual(dest.read_bytes(), b"data")

    def test_expiry_keeps_errors(self):
        cert = dict(sha256="new", issuer="Test", expires=4000000000)
        report = dict(
            sites=[
                dict(name="unmatched.example", origin=cert),
                dict(name="offline.example", error="timeout"),
            ],
            stored=[],
        )
        result = compare(report, days=30, public=False)
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["sites"]), 2)
        self.assertEqual(result["checked"], 2)

    def test_windows_stdin(self):
        host = Server.direct("demo", "windows")
        host.run = Mock()
        host.script("[Console]::In.ReadToEnd()", stdin=b"only-stdin")
        self.assertEqual(host.run.call_args.kwargs["data"], b"only-stdin")
        self.assertNotIn("only-stdin", host.run.call_args.args[0])
        with self.assertRaises(ValueError):
            Server.direct("demo").script("true", stdin=b"ignored")
