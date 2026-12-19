"""端到端回归，所有可写数据均在临时目录。"""

import json
import os
import tempfile
import unittest
import time
import sys
from pathlib import Path
from unittest.mock import patch
from disk_cleaner import cli, reporting
from disk_cleaner.history import History


class Workflows(unittest.TestCase):
    def setUp(self):
        base = Path.cwd() / "outputs/tmp/cli-sandbox"
        base.mkdir(exist_ok=True, parents=True)
        tmp = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        env = patch.dict(
            os.environ,
            {
                "XDG_" + k.upper() + "_HOME": str(self.base / k)
                for k in ("config", "cache", "data", "state")
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.home = patch.object(Path, "home", return_value=self.base)
        self.home.start()
        self.addCleanup(self.home.stop)
        self.work = self.base / "work"
        self.work.mkdir()
        self.sample = self.work / "中文 test.txt"
        self.sample.write_text("demo")

    def run_cli(self, *args):
        return cli.run(cli.parser().parse_args(list(map(str, args))))

    def test_scope_and_methods(self):
        d = self.run_cli("scan", "--mode", "full", "--root", self.work)
        self.assertEqual(d["files"], 1)
        for args in [
            ("plan", "--scan-id", d["scan_id"]),
            ("plan", "--action", "trash"),
            ("execute", "--action", "trash"),
            ("plan", "--root", self.work, "--path", self.base),
            ("execute", "--items", "A", "--plan", "x"),
        ]:
            with self.assertRaises(ValueError):
                self.run_cli(*args)
        self.assertTrue(self.sample.exists())

    def test_preview_and_execute(self):
        p = self.run_cli("plan", "--path", self.sample, "--action", "purge")
        self.assertEqual(len(p["items"]), 1, p)
        args = ["execute", "--items", "A", "--plan", p["plan_id"]]
        self.assertEqual(self.run_cli(*args)["status"], "dry_run")
        self.assertTrue(self.sample.exists())
        if sys.platform == "darwin":
            self.assertEqual(self.run_cli(*args, "--confirm")["status"], "completed")
            self.assertFalse(self.sample.exists())
            self.assertEqual(len(self.run_cli("history")["operations"]), 1)

    def test_project_must_not_displace_global(self):
        global_path = self.base / ".agents"
        global_path.mkdir()
        (global_path / "agent_config.toml").write_text(
            '[disk_cleaner]\nprotect=["' + str(self.sample) + '"]'
        )
        project = self.base / "agent_config.toml"
        project.write_text("[dummy]")
        self.assertFalse(
            self.run_cli("plan", "--config", project, "--path", self.work)["items"]
        )

    def test_rule_blocks_parent(self):
        cfg = self.base / "config/disk-cleaner"
        cfg.mkdir(parents=True)
        (cfg / "config.toml").write_text(
            '[[rules]]\nname="保护"\npattern="*/work/*.txt"\naction="protect"'
        )
        self.assertFalse(self.run_cli("plan", "--path", self.work)["items"])

    def test_private_export(self):
        data = self.run_cli("scan", "--mode", "full", "--root", self.work)
        data.update(sanitized=True, history=[], operations=[], changes=[], services=[])
        safe = reporting.sanitized(data)
        self.assertNotIn(str(self.base), json.dumps(safe))
        path = self.base / "review.html"
        reporting.write_report(
            dict(sanitized=False, extra="</script><script>alert(1)</script>"), path
        )
        self.assertNotIn("<script>alert(1)", path.read_text())

    def test_history_growth_unknown_and_forecast(self):
        h = History(self.base)
        self.addCleanup(h.db.close)
        d = dict(
            machine_id="demo",
            disk_id="test",
            capacity_bytes=500 * 10**9,
            available_bytes=100 * 10**9,
        )
        for i in range(5):
            d["available_bytes"] -= 15 * 10**9
            h.add(
                dict(disk=d, directories=[dict(path="/", allocated_bytes=i)]),
                "/",
                "full",
                ts=time.time() - (4 - i) * 86400,
                key=str(i),
            )
        self.assertEqual(h.compare("0", "4")["changes"][0]["growth_bytes"], 4)
        self.assertIn("forecast", h.warnings(d, {}, True))
        self.assertFalse(h.warnings(d, {}, True))
        d["available_bytes"] = None
        key = h.add(dict(disk=d), "/", "baseline", "imported")
        self.assertIsNone(h.compare(key, "4")["consumed_bytes"])
