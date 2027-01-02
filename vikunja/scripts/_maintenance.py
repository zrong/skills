"""验收与演练入口共用的清单、阶段报告和远程调用。"""

import argparse
import json
import re
from pathlib import Path

from _audit import Audit, check
from _common import _resolve_api_key, _week_range
from agent_config import load_section

HERE = Path(__file__).resolve().parent


def version(value):
    if not re.fullmatch(r"[0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8}", value):
        raise argparse.ArgumentTypeError("需要 X.Y.Z")
    return tuple(map(int, value.split(".")))


def arguments(lab, argv):
    p = argparse.ArgumentParser(
        description="隔离演练" if lab else "只读验收", allow_abbrev=False
    )
    for key in ("inventory", "host", "stack", "postgres"):
        p.add_argument("--" + key, required=lab)
    p.add_argument("--service", default="vikunja")
    p.add_argument("--purpose", default="default")
    p.add_argument("--config")
    p.add_argument("--non-interactive", action="store_true")
    p.add_argument("--week")
    p.add_argument("--target", required=lab)
    p.add_argument("--migrations")
    if lab:
        p.add_argument("--source", required=True)
        p.add_argument("--target-id", required=True)
        p.add_argument("--apply", action="store_true")
        p.set_defaults(deep=True, attachments=True)
    else:
        for flag in ("deep", "attachments", "smtp", "require-restricted"):
            p.add_argument("--" + flag, action="store_true")
        p.add_argument("--baseline")
    a = p.parse_args(argv)
    opts = (a.inventory, a.host, a.stack, a.postgres)
    if a.week is not None:
        try:
            if _week_range(a.week)[0].strftime("%G-W%V") != a.week:
                raise ValueError
        except ValueError:
            p.error("需要有效的 ISO 周 YYYY-Www")
    if a.deep and not all(opts):
        p.error("深度检查需要 inventory、host、stack 和 postgres")
    if not a.deep and (any(opts) or a.smtp or a.require_restricted or a.migrations):
        p.error("服务器参数需要 --deep")
    if a.deep and not all(
        re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", s)
        for s in (a.service, a.postgres, a.stack)
    ):
        p.error("目标名称无效")
    try:
        if a.target is not None:
            version(a.target)
        if lab and (
            version(a.source) >= version(a.target)
            or not re.fullmatch("sha256:[a-f0-9]{64}", a.target_id)
        ):
            p.error("需要更高的版本和已核实的本地镜像 ID")
    except argparse.ArgumentTypeError as exc:
        p.error(str(exc))
    return a


def remote(a, base, key, lab, report):
    from server_core import Server, smtp_probe
    from server_core.compose_release import inspect_release
    from server_core.inventory import path
    from server_core.worker import run_worker

    node = Server.from_inventory(a.inventory, a.host, a.purpose)
    report["stage"] = "instance"
    release = inspect_release(node, a.stack, a.service, "vikunja/vikunja", "")
    check(release["current"] == (a.source if lab else report["version"]))
    payload = dict(
        directory=path(node.paths["app"] + "/" + a.stack),
        service=a.service,
        postgres=a.postgres,
        base=base,
        image_id=release["image_id"],
    )
    modules = ["_common", "_audit", "_postgres"]
    if lab:
        modules.append("_lab")
        payload.update(
            key=key,
            week=a.week,
            target=a.target,
            source=a.source,
            target_id=a.target_id,
        )
    else:
        payload.update(smtp=a.smtp, require_restricted=a.require_restricted)
    files = [HERE / (name + ".py") for name in modules]
    if not lab and a.smtp:
        files.insert(0, Path(smtp_probe.__file__))
    report["stage"] = "remote"
    result = run_worker(
        node, files, "rehearse" if lab else "verify", payload, timeout=1800
    )
    if "error" in result:
        if result["error"] in (
            "source",
            "runtime",
            "database",
            "smtp",
            "images",
            "snapshot",
            "isolation",
            "upgrade",
            "rollback",
            "cleanup",
            "consistency",
        ):
            report["stage"] = result["error"]
        raise ValueError
    return result


def compare_baseline(current, previous):
    check(previous["status"] == "ok" and previous["api"] == current["api"])
    if "database" in previous:
        check(previous["database"]["data"] == current["database"]["data"])
        check(
            set(previous["database"]["migrations"])
            <= set(current["database"]["migrations"])
        )


def execute(a, lab, report):
    if lab and not a.apply:
        report.update(
            status="plan",
            source=a.source,
            target=a.target,
            steps=["snapshot", "isolation", "upgrade", "rollback", "cleanup"],
        )
        return
    report["stage"] = "config"
    config, _ = load_section("vikunja", HERE.parent, path=a.config)
    base = config["base_url"].rstrip("/")
    key = _resolve_api_key(config, "vikunja")
    api = Audit(base, key)
    if a.migrations:
        report["stage"] = "migrations"
        ids = sorted(Path(a.migrations).read_text().split())
        check(
            ids
            and len(set(ids)) == len(ids)
            and all(re.fullmatch("[0-9]{14}", s) for s in ids)
        )
    if not lab:
        report["stage"] = "api"
        report["version"] = api.version()
        check(not a.target or report["version"] == a.target)
        report["api"] = api.snapshot(a.week, a.attachments)
    if a.deep:
        report["stage"] = "inventory"
        report.update(remote(a, base, key, lab, report))
        report["stage"] = "consistency"
        if a.attachments:
            check(
                report["database"]["data"]["attachment_digest"]
                == report["api"]["attachment_digest"]
            )
        if a.migrations:
            report["stage"] = "migrations"
            check(ids == report["database"]["migrations"])
    if not lab and a.baseline:
        report["stage"] = "baseline"
        compare_baseline(report, json.loads(Path(a.baseline).read_text()))
    report.pop("stage")
    report["status"] = "ok"


def main(lab=False, argv=None):
    args = arguments(lab, argv)
    report = {}
    try:
        execute(args, lab, report)
    except Exception:
        print(json.dumps({"status": "error", "stage": report.get("stage", "config")}))
        return 1
    print(json.dumps(report))
    return 0
