import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch, Mock
from server_core import Inventory, Server
from server_core.transport import rsync_args
from server_core.operations import tailscale, service
from server_core.bootstrap import script, COMPONENTS
from server_core.audit import policies, names
from server_core.caddy import reload
from server_core.tls import compare, migration_plan
from server_core.cli import main


def fixture():
    return dict(
        defaults=dict(layout={"docker": "/data/docker"}),
        groups={"web": {"layout": {"app": "/data/app"}}},
        hosts={
            "demo": {
                "group": "web",
                "connections": {"default": {"ssh": "demo"}},
                "layout": {"app": "/srv/demo"},
                "caddy": {"container": "proxy"},
            }
        },
    )


class Tests(unittest.TestCase):
    def setUp(self):
        self.node = Server.from_inventory(fixture(), "demo")

    def test_layout(self):
        self.assertEqual(self.node.paths["app"], "/srv/demo")
        self.assertEqual(self.node.paths["docker"], "/data/docker")
        self.assertEqual(self.node.paths["containerd"], "/srv/containerd")
        self.assertEqual(
            Server.from_inventory(fixture(), "demo", overrides={"app": "/opt"}).paths[
                "app"
            ],
            "/opt",
        )

    def test_wrong_scope(self):
        with self.assertRaises(ValueError):
            Server.from_inventory(fixture(), "demo", "root")
        for bad in (
            "-oProxyCommand=x",
            "../name",
            "root@host;echo",
            "a@b@c",
            "user@-p",
        ):
            with self.assertRaises(ValueError):
                Server.direct(bad)
        for bad in ("/", "/srv/../etc", "~", "/data;ls"):
            with self.assertRaises(ValueError):
                Server.from_inventory(fixture(), "demo", overrides={"docker": bad})

    def test_reject_secrets(self):
        f = fixture()
        f["hosts"]["demo"]["connections"]["default"]["password"] = "unused"
        with self.assertRaises(ValueError):
            Inventory(f)

    def test_route(self):
        self.node.route.update(expect=dict(user="ops", hostname="demo"))
        with (
            patch("server_core.transport.config", return_value={"user": "root"}),
            self.assertRaises(ValueError),
        ):
            self.node.ssh()

    def test_no_auth_retry(self):
        self.node.route["fallback"] = "alt"
        with patch(
            "server_core.transport.run",
            side_effect=subprocess.CalledProcessError(
                255, [], stderr=b"Permission denied"
            ),
        ) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                self.node.run("true")
            self.assertEqual(run.call_count, 1)

    def test_fallback_once(self):
        self.node.route["fallback"] = "alt"
        with (
            patch("server_core.transport.config", return_value={"user": "ops"}),
            patch(
                "server_core.transport.run",
                side_effect=[
                    subprocess.CalledProcessError(255, [], stderr=b"No route to host"),
                    b"ok",
                ],
            ) as run,
        ):
            self.assertEqual(self.node.run("true"), b"ok")
            self.assertEqual(run.call_args.args[-2], "alt")
            self.assertEqual(run.call_count, 2)

    def test_dry(self):
        with patch.object(self.node, "run") as run:
            self.node.upload(__file__, "/dest")
            self.node.download("/src", "file")
            service(self.node, "test", "restart")
            tailscale(self.node, "accept-dns")
            reload(self.node, "/previous")
            run.assert_not_called()
        args = rsync_args(self.node.ssh(), "src/", "/dest/")
        self.assertIn("--dry-run", args)
        self.assertIn("StrictHostKeyChecking=yes", args[args.index("-e") + 1])
        self.assertEqual(args[-1], "demo:/dest/")

    def test_rollback(self):
        self.node.run = Mock(side_effect=[b"", b"", RuntimeError(), b""])
        with self.assertRaises(RuntimeError):
            reload(self.node, "/previous", apply=True)
        self.assertIn("reload --config /previous", self.node.run.call_args.args[0])

    def test_scripts(self):
        for c in COMPONENTS:
            body = script(self.node, c, key="ssh-ed25519 AAAA")
            subprocess.run(["sh", "-n"], input=body.encode(), check=True)
            self.assertNotIn("mkfs", body)
        with self.assertRaises(ValueError):
            script(Server.direct("storage", "nas"), "dirs")
        with self.assertRaises(ValueError):
            script(self.node, "account", user="root", key="ssh-ed25519 AAAA")

    def test_policy(self):
        obj = {
            "apps": {
                "tls": {
                    "automation": {
                        "policies": [
                            {
                                "issuers": [
                                    {
                                        "ca": "https://example.com/test",
                                        "external_account": {"key": "secret"},
                                    }
                                ]
                            }
                        ]
                    }
                }
            }
        }
        self.assertNotIn("secret", json.dumps(policies(obj)))
        self.assertEqual(
            list(names({"host": ["example.com", "localhost"]})), ["example.com"]
        )

    def test_evidence(self):
        cert = dict(sha256="new", issuer="Test", expires=4000000000)
        r = dict(
            sites=[dict(name="example.com", origin=cert)],
            stored=[cert, {"sha256": "old"}],
        )
        with patch("server_core.tls.probe", return_value=cert):
            self.assertTrue(compare(r)["ok"])
        self.assertTrue(migration_plan(r["sites"][0], "Test", "old")["verified"])
        self.assertFalse(migration_plan(r["sites"][0], "Test", "new")["verified"])
        with patch("server_core.tls.probe", side_effect=OSError):
            self.assertFalse(compare(r)["ok"])

    def test_tailscale(self):
        self.node.run = Mock(
            return_value=b'{"BackendState":"Running","Peer":{"node":{"HostName":"sample","PublicKey":"excluded"}}}'
        )
        result = tailscale(self.node, "peers")
        self.assertTrue(result["ok"])
        self.assertNotIn("excluded", str(result))

    def test_selectors(self):
        from contextlib import redirect_stderr
        import io

        with self.assertRaises(ValueError):
            self.node.upload("missing-upload-test-input", "/target")
        self.assertEqual(self.node.upload(__file__, "/target")["remote"], "/target")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(fixture(), ["list", "--host", "demo", "--group", "wrong"])
        with patch("builtins.print") as output:
            self.assertEqual(
                main(argv=["--ssh", "demo", "--path", "app=/opt/apps", "info"]), 0
            )
            self.assertIn("/opt/apps", output.call_args.args[0])
        with patch.object(Server, "upload") as upload, patch("builtins.print"):
            self.assertEqual(
                main(
                    argv=[
                        "--ssh",
                        "demo",
                        "upload",
                        "--item",
                        __file__,
                        "--remote",
                        "/other",
                        "--apply",
                        "--confirm",
                        "demo/upload/" + __file__ + "//target",
                    ]
                ),
                1,
            )
            upload.assert_not_called()

    def test_entry(self):
        example = Path(__file__).resolve().parents[2] / "assets/inventory.example.toml"
        with (
            patch("builtins.print"),
            patch.object(Server, "script", return_value=b"ok") as execute,
        ):
            self.assertEqual(
                main(argv=["--inventory", str(example), "host", "list"]), 0
            )
            self.assertEqual(main(argv=["--ssh", "demo", "storage", "status"]), 0)
            self.assertEqual(
                main(argv=["--ssh", "demo", "bootstrap", "dirs", "--apply"]), 1
            )
            self.assertEqual(execute.call_count, 1)
