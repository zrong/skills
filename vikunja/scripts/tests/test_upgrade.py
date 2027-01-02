"""只使用合成数据。禁止在测试中访问真实实例。"""

import io
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _audit as audit
import _lab as lab
import _maintenance as cli
import _postgres as pg


class Verification(unittest.TestCase):
    def test_api_pagination_week_and_binary_digest(self):
        a = audit.Audit("https://tasks.example.org/api/v1", "example")
        task = dict(
            id=2,
            project_id=3,
            title="sample-title",
            done=True,
            end_date="2025-01-06T01:00:00Z",
            done_at="2025-01-02T01:00:00Z",
            attachments=[dict(id=1, file={"id": 5})],
        )
        a.get = Mock(
            side_effect=[
                ([{"id": 3, "title": "test"}], "1"),
                ([task], "2"),
                ([dict(task, id=4, done=False, attachments=[])], "2"),
                ([task], "1"),
                "checksum",
            ]
        )
        data = a.snapshot("2025-W02", True)
        self.assertEqual(
            (data["tasks"], data["week_tasks"], data["done"], data["attachments"]),
            (2, 2, 1, 1),
        )
        self.assertNotIn("sample-title", str(data))
        a.get.assert_called_with("tasks/2/attachments/1", binary=True)

    def test_refuse_partial_results(self):
        a = audit.Audit("https://tasks.example.org/api/v1", "example")
        for pages in [
            [([{"id": 2}], "2"), ([{"id": 2}], "2")],
            [([], "2")],
            [({"error": "invalid"}, None)],
        ]:
            a.get = Mock(side_effect=pages)
            with self.assertRaises(ValueError):
                a.rows("tasks")

    def test_no_redirect_or_http_credentials(self):
        for url in [
            "http://example.org/api/v1",
            "https://u:p@example.org/api/v1",
            "https://example.org/api/v1?key=1",
        ]:
            with self.assertRaises(ValueError):
                audit.Audit(url, "example")
        self.assertIsNone(audit.NoRedirect().redirect_request(None))

    def test_attachments_only_ignore_empty_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "1").write_bytes(b"abc")
            (root / ".tmp").mkdir()
            self.assertEqual(pg.file_snapshot(root, {1: 3}, True)[1], {1: b"abc"})
            for p in [root / ".tmp" / "2", root / "other"]:
                p.touch()
                with self.assertRaises(ValueError):
                    pg.file_snapshot(root, {1: 3})
                p.unlink()
            (root / "2").symlink_to(root / "1")
            with self.assertRaises(ValueError):
                pg.file_snapshot(root, {1: 3, 2: 3})

    def test_migration_and_baseline_drift(self):
        old = dict(
            status="ok",
            api={"tasks": 1},
            database=dict(migrations=["a"], data={"done": 1}),
        )
        current = dict(old, database=dict(migrations=["a", "b"], data={"done": 1}))
        cli.compare_baseline(current, old)
        for change in [
            dict(api={}),
            dict(database=dict(migrations=["b"], data={"done": 1})),
            dict(database=dict(data={})),
        ]:
            with self.assertRaises(ValueError):
                cli.compare_baseline(dict(current, **change), old)

    def test_failure_does_not_echo_data(self):
        stream = io.StringIO()
        with (
            patch.object(
                cli, "load_section", side_effect=ValueError("private-example")
            ),
            redirect_stdout(stream),
        ):
            self.assertEqual(cli.main(argv=[]), 1)
        self.assertEqual(
            json.loads(stream.getvalue()), dict(status="error", stage="config")
        )

    def test_verify_does_not_silently_skip_deep(self):
        for args in (
            ["--smtp"],
            ["--deep"],
            ["--host", "demo"],
            ["--migrations", "ids"],
        ):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.arguments(False, args)

    def test_login_disabled_if_tls_not_required(self):
        with self.assertRaises(ValueError):
            pg.smtp(
                dict(VIKUNJA_MAILER_ENABLED="true", VIKUNJA_MAILER_SKIPTLSVERIFY="true")
            )


class Rehearsal(unittest.TestCase):
    args = (
        "--inventory demo --host sample --stack app --postgres pg --source 1.0.0 --target 1.1.0 --target-id".split()
        + ["sha256:" + "0" * 64]
    )

    def test_plan_never_reads_credentials_or_connects(self):
        with (
            patch.object(cli, "load_section") as cfg,
            patch.object(cli, "remote") as remote,
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(cli.main(True, self.args), 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "plan")
            cfg.assert_not_called()
            remote.assert_not_called()

    def test_no_downgrade_or_short_apply(self):
        for extra in [
            ["--target", "0.9.0"],
            ["--app"],
            ["--stack", "../other"],
            ["--target-id", "latest"],
            ["--week", "2025-W99"],
        ]:
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                cli.arguments(True, self.args + extra)

    def test_restore_uses_new_role(self):
        admin = Mock(container="isolated")
        with (
            patch.object(lab, "docker") as docker,
            patch.object(pg.Database, "read", return_value="t"),
        ):
            db, _ = lab.restore(admin, "rollback", b"PGDMP")
            self.assertEqual(db.user, "role_rollback")
            self.assertIn("NOSUPERUSER", admin.query.call_args.args[0])
            self.assertIn("--single-transaction", docker.call_args.args)
            self.assertNotIn("postgres", docker.call_args.args)
            with self.assertRaises(ValueError):
                lab.restore(admin, "prod", b"PGDMP")

    def test_wrong_network_cleans_only_created_id(self):
        cid = "a" * 64
        with (
            patch.object(lab, "docker", return_value=cid.encode()) as docker,
            patch.object(
                lab,
                "inspect",
                return_value={
                    "NetworkSettings": {"Networks": {"wrong": {"NetworkID": "x"}}}
                },
            ),
        ):
            with self.assertRaises(ValueError), ExitStack() as stack:
                lab.start(stack, "expected", "image", {})
            docker.assert_called_with("rm", "-fv", cid)

    def test_upgrade_failure_stops_before_rollback_and_cleans(self):
        cleanup = Mock()

        def create(stack, image):
            stack.callback(cleanup)
            return "net", db, "host"

        db = Mock()
        report = {}
        target = {
            "Id": "new",
            "Config": {"Labels": {"org.opencontainers.image.version": "1.1.0"}},
        }
        with (
            patch.object(
                lab, "source", return_value=({}, {"Image": "pg"}, db, None, {})
            ),
            patch.object(lab, "inspect", return_value=target),
            patch.object(lab, "evidence", return_value=({}, {}, [])),
            patch.object(lab, "sandbox", side_effect=create),
            patch.object(lab, "docker", return_value=b"TABLE DATA public tasks"),
            patch.object(lab, "trial", side_effect=ValueError) as trial,
        ):
            with self.assertRaises(ValueError):
                lab.rehearse(dict(target="1.1.0", target_id="new"), report)
            cleanup.assert_called_once()
            trial.assert_called_once()
            self.assertEqual(report["stage"], "upgrade")
