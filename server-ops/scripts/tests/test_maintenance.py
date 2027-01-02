"""公共维护组件离线回归，不使用真实服务。"""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from server_core import _image_import as importer
from server_core import image_transfer as transfer
from server_core import smtp_probe
from server_core.worker import run_worker


def archive(tags=None):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, item in [
            ("manifest.json", [dict(RepoTags=tags, Config="config")]),
            (
                "config",
                dict(os="linux", architecture="amd64", rootfs=dict(diff_ids=["layer"])),
            ),
        ]:
            data = json.dumps(item).encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return stream.getvalue()


class Maintenance(unittest.TestCase):
    def test_dry_run_and_reject_unsafe(self):
        node = Mock(host={"platform": "linux"}, paths={"tmp": "/srv/tmp"})
        args = ["example/tool", "1.2.3", "sha256:" + "a" * 64, "linux/amd64"]
        with patch.object(transfer, "run") as run:
            self.assertEqual(
                transfer.transfer(node, *args, pull=True)["status"], "plan"
            )
            for index, bad in enumerate(("-bad", "latest", "sha256:a", "x")):
                inputs = args.copy()
                inputs[index] = bad
                with self.assertRaises(ValueError):
                    transfer.transfer(node, *inputs, apply=True)
            node.ssh.assert_not_called()
            run.assert_not_called()

    def test_receive_refuses_corruption_tagged_archives_and_wrong_platform(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(importer, "docker", return_value="linux/x86_64") as docker,
        ):
            for blob, platform, dirty in [
                (archive(), "linux/amd64", True),
                (archive(["x"]), "linux/amd64", False),
                (archive(), "linux/arm64", False),
            ]:
                with self.assertRaises(ValueError):
                    importer.receive(
                        tmp,
                        "example/tool:1",
                        platform,
                        "bad" if dirty else hashlib.sha256(blob).hexdigest(),
                        io.BytesIO(blob),
                    )
            self.assertEqual({c.args[0] for c in docker.call_args_list}, {"info"})

    def test_existing_tag_never_replaced(self):
        blob = archive()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                importer, "docker", side_effect=["linux/amd64", "id"] * 2
            ) as docker,
            patch.object(importer, "verify", side_effect=[None, ValueError]),
        ):

            def receive():
                return importer.receive(
                    tmp,
                    "example/tool:1",
                    "linux/amd64",
                    hashlib.sha256(blob).hexdigest(),
                    io.BytesIO(blob),
                )

            self.assertEqual(receive(), "unchanged")
            with self.assertRaises(ValueError):
                receive()
            self.assertTrue(
                all(
                    "tag" not in c.args and "load" not in c.args
                    for c in docker.call_args_list
                )
            )

    def test_smtp_requires_tls_and_no_delivery(self):
        with patch.object(smtp_probe.smtplib, "SMTP") as factory:
            conn = factory.return_value.__enter__.return_value
            conn.login.return_value = (235, b"")
            smtp_probe.authenticate("mail.example.org", 587, "demo", "example")
            self.assertEqual([c[0] for c in conn.method_calls], ["starttls", "login"])
            self.assertTrue(conn.starttls.call_args.kwargs["context"].check_hostname)
            conn.login.return_value = (503, b"")
            with self.assertRaises(ValueError):
                smtp_probe.authenticate("mail.example.org", 587, "demo", "example")

    def test_worker_arguments_stay_on_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "sample.py"
            script.write_text(
                "def probe(args,r):\n r['stage']='probe'\n raise ValueError(args['value'])\n"
            )
            node = Mock(host={"platform": "nas"})

            def local(cmd, *, data, timeout):
                self.assertNotIn("example-value", str(cmd))
                return subprocess.run(
                    [sys.executable, *cmd[1:]],
                    input=data,
                    capture_output=True,
                    check=True,
                ).stdout

            node.run.side_effect = local
            self.assertEqual(
                run_worker(node, [script], "probe", {"value": "example-value"}),
                {"error": "probe"},
            )
            with self.assertRaises(ValueError):
                run_worker(node, [script, script], "probe", {})
