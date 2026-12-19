"""自然语言入口下的确定性命令。所有写入必须有明确的对象和意图。"""

import argparse
import json
import os
import re
import sys
import time
import sqlite3
import subprocess
from pathlib import Path
from .config import Settings
from .history import History
from . import scanner, providers


def size(value):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmgt]?)(i?)b?", value.lower())
    if not m:
        raise argparse.ArgumentTypeError("容量示例 10GB 或 16MiB")
    return int(float(m[1]) * (1024 if m[3] else 1000) ** " kmgt".index(m[2]))


def days(value):
    return int(value.removesuffix("d"))


def parser():
    p = argparse.ArgumentParser(description="磁盘空间管理与清理", allow_abbrev=False)
    p.add_argument(
        "command",
        choices="doctor inspect status emergency scan diff history large-files duplicates processes plan execute archive restore remote-verify rules report maintenance".split(),
    )
    p.add_argument("operation", nargs="?", choices=["verify", "stop", "list"])
    p.add_argument("--root", type=Path, default=Path("/"))
    p.add_argument("--config")
    p.add_argument("--profile")
    p.add_argument(
        "--mode", choices=["quick", "full", "deep", "incremental"], default="quick"
    )
    p.add_argument(
        "--format", choices=["json", "table", "markdown", "html"], default="json"
    )
    p.add_argument("--unit", choices=["GB", "GiB"], default="GB")
    p.add_argument("--since", type=days)
    p.add_argument("--scan-id")
    p.add_argument("--before")
    p.add_argument("--after")
    p.add_argument("--min-size", type=size)
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--path", type=Path, action="append")
    p.add_argument("--keep", type=Path)
    p.add_argument("--action", choices=["trash", "purge"])
    p.add_argument("--plan")
    p.add_argument("--items")
    goals = p.add_mutually_exclusive_group()
    goals.add_argument("--target-free", type=size)
    goals.add_argument("--target-release", type=size)
    p.add_argument("--pid", type=int)
    p.add_argument("--fingerprint")
    p.add_argument("--source", type=Path)
    p.add_argument("--dest", type=Path)
    p.add_argument("--archive-id")
    p.add_argument("--disk-id")
    p.add_argument("--level", choices=["L1", "L2", "L3"], default="L2")
    p.add_argument("--provider", choices=["filebrowser", "object-storage"])
    p.add_argument("--target")
    p.add_argument("--key")
    for name in (
        "non-interactive",
        "details",
        "progress",
        "resume",
        "notify",
        "native",
        "sanitized",
        "metadata-only",
        "save",
    ):
        p.add_argument("--" + name, action="store_true")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--confirm", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    return p


def require(*args):
    if not all(args):
        raise ValueError("缺少必要参数或参数不适用于该命令，请查阅命令参考")


def current(root):
    return scanner.disk(
        Path("/System/Volumes/Data")
        if sys.platform == "darwin" and root == Path("/")
        else root
    )


def fields(a, cfg):
    rules = cfg.settings["scan"]
    exclude = [str(p) for p in (cfg.cache, cfg.data, cfg.state, cfg.config)]
    exclude.extend(rules.get("exclude", []))
    exclude.extend(r["pattern"] for r in cfg.rules if r.get("action") == "ignore")
    return dict(
        max_depth=15,
        exclude=exclude,
        large_bytes=a.min_size or 100_000_000,
        quick_paths=rules.get("quick_paths", [])
        if a.root in (Path("/"), Path.home())
        else [],
        progress=(lambda info: print(json.dumps(info), file=sys.stderr, flush=True))
        if a.progress
        else None,
        resume=a.resume,
    )


def run(a):
    cmd = a.command
    allowed = {
        "path": {"plan", "inspect"},
        "keep": {"plan"},
        "action": {"plan"},
        "scan_id": {"plan", "large-files", "report"},
        "plan": {"execute", "report"},
        "items": {"execute"},
        "target_free": {"plan"},
        "target_release": {"plan"},
        "pid": {"processes"},
        "fingerprint": {"processes"},
        "source": {"archive", "remote-verify"},
        "dest": {"archive", "restore"},
        "archive_id": {"archive", "restore", "plan"},
        "disk_id": {"archive", "restore"},
        "provider": {"remote-verify"},
        "target": {"remote-verify"},
        "key": {"remote-verify"},
        "before": {"diff"},
        "after": {"diff"},
        "since": {"history", "report", "diff", "archive"},
        "native": {"scan", "status"},
        "notify": {"scan", "status"},
        "resume": {"scan"},
        "metadata_only": {"archive"},
        "save": {"report"},
        "min_size": {"scan", "duplicates", "large-files"},
    }
    for option, commands in allowed.items():
        if getattr(a, option) not in (None, False) and cmd not in commands:
            raise ValueError(f"{cmd} 不接受 --{option.replace('_', '-')}")
    if a.min_size is not None:
        require(a.min_size > 0)
    if a.target_free is not None or a.target_release is not None:
        require(a.target_free or a.target_release)
    if a.action or a.keep:
        require(a.path)
    if a.path:
        require(not a.scan_id)
    if cmd == "plan" and not a.path:
        require(a.scan_id)
    if cmd == "plan" and (a.keep or a.archive_id):
        require(a.path, len(a.path) == 1, not (a.keep and a.archive_id))
    if a.min_size and cmd == "large-files":
        require(a.scan_id)
    if a.pid or a.fingerprint:
        require(a.operation == "stop")
    if a.metadata_only or cmd == "archive" and (a.archive_id or a.since):
        require(a.operation == "verify")
    if a.operation == "verify":
        require(not a.source, not a.dest, not a.confirm)
    if cmd in (
        "plan",
        "execute",
        "archive",
        "restore",
        "processes",
        "maintenance",
        "remote-verify",
    ):
        if cmd != "plan":
            require(a.root == Path("/"))
        require(a.mode == "quick")
    if a.path:
        require(
            all(p.expanduser().is_absolute() and ".." not in p.parts for p in a.path)
        )
    if a.confirm and cmd == "processes":
        require(a.operation == "stop")
    a.root = a.root.expanduser().resolve(strict=True)
    require(0 < a.limit <= 10000, a.since is None or a.since > 0)
    if a.save:
        require(a.format == "html")
    if a.operation:
        require(
            (cmd, a.operation)
            in [("archive", "verify"), ("processes", "stop"), ("rules", "list")]
        )
    if a.command != "scan" and a.mode != "quick":
        raise ValueError("仅 scan 支持 --mode")
    if a.level != "L2":
        require(cmd == "archive" and not a.operation)
    if cmd == "emergency":
        focus = (
            [
                str(Path.home() / k)
                for k in providers.HOME_RULES
                if providers.HOME_RULES[k][0] in ("node", "go", "python", "homebrew")
            ]
            if a.root in (Path.home(), Path("/"))
            else []
        )
        result = scanner.scan(
            a.root, "emergency", Path.home() / ".cache/disk-cleaner", quick_paths=focus
        )
        from types import SimpleNamespace

        result["candidates"] = providers.candidates(
            result, SimpleNamespace(rules=[], protected=[])
        )
        result["directories"] = result["directories"][: a.limit]
        result["large_files"] = result["large_files"][: a.limit]
        return result
    cfg = Settings(a.profile, a.config)
    if cmd == "doctor":
        return dict(
            platform=sys.platform,
            python=sys.version.split()[0],
            tools=providers.detect(),
            directories={
                k: str(getattr(cfg, k)) for k in ["state", "config", "cache", "data"]
            },
            profile=cfg.profile,
            write_supported=sys.platform == "darwin" and os.geteuid() != 0,
        )
    if cmd == "inspect":
        from .diagnostics import inspect

        require(a.path)
        return dict(inspections=[inspect(p) for p in a.path])
    if cmd == "rules":
        return dict(
            profile=cfg.profile,
            rules=cfg.rules,
            protected=list(map(str, cfg.protected)),
            settings=cfg.settings,
        )
    if cmd == "status" and not a.notify:
        return dict(disk=current(a.root), native=providers.native() if a.native else {})
    if cmd == "plan" and a.path and len(a.path) > 100:
        raise ValueError("定向清理请分批指定")
    if a.confirm:
        require(
            sys.platform == "darwin",
            os.geteuid() != 0,
            cmd
            in (
                "execute",
                "processes",
                "archive",
                "restore",
                "remote-verify",
                "maintenance",
            ),
        )
    cfg.init()
    history = History(cfg.state)
    try:
        return with_history(a, cfg, history)
    finally:
        history.db.close()


def with_history(a, cfg, history):
    cmd = a.command
    if cmd == "processes":
        from . import processes

        if not a.operation:
            return processes.audit()
        require(a.pid, a.fingerprint)
        from .safety import lock

        with lock(cfg.state):
            result = processes.stop(a.pid, a.fingerprint, confirm=a.confirm)
            if a.confirm:
                history.record(cmd, result)
            return result
    if cmd == "maintenance":
        if not a.confirm:
            return dict(
                status="dry_run",
                retention=cfg.settings["retention"],
                storage=history.usage(cfg),
            )
        from .safety import lock

        with lock(cfg.state):
            return history.maintain(cfg.settings["retention"], cfg)
    if cmd in ("archive", "restore", "remote-verify"):
        from . import archive, remote

        if cmd == "archive" and a.operation == "verify":
            return archive.verify(
                cfg.data,
                a.archive_id or "all",
                since_days=a.since,
                full=not a.metadata_only,
                protected=cfg.protected,
                rules=cfg.rules,
            )
        if cmd == "remote-verify":
            require(a.source, a.provider, a.target, a.key)
            return remote.verify_remote(
                a.source,
                a.provider,
                a.target,
                a.key,
                confirm=a.confirm,
                protected=cfg.protected,
                rules=cfg.rules,
            )
        require(a.dest)
        args = dict(
            confirm=a.confirm,
            disk_id=a.disk_id,
            state=cfg.state,
            protected=cfg.protected,
            rules=cfg.rules,
        )
        if cmd == "restore":
            require(a.archive_id)
            result = archive.restore(cfg.data, a.archive_id, a.dest, **args)
        else:
            require(a.source)
            result = archive.archive(cfg.data, a.source, a.dest, level=a.level, **args)
        if a.confirm:
            history.record(cmd, result)
        return result
    if cmd == "execute":
        from . import safety

        require(a.plan, a.items, re.fullmatch("[0-9a-f]{64}", a.plan))
        paths = [Path(i["path"]) for i in safety.read_plan(cfg.state, a.plan)["items"]]
        result = safety.execute(
            cfg.state,
            a.plan,
            a.items,
            dry_run=not a.confirm,
            confirm=a.confirm,
            archive_data=cfg.data,
            rules=cfg.rules,
            rules_digest=cfg.digest,
            protected=providers.protected(cfg, paths),
            details=a.details,
        )
        if a.confirm:
            history.record(cmd, result)
        return result
    d = current(a.root)
    rows = history.rows(d, a.since or 90)

    def latest():
        matches = [
            r for r in rows if r["root"] == str(a.root) and r["origin"] == "measured"
        ]
        if not a.scan_id and not matches:
            raise ValueError("没有相应范围的历史扫描，请先 scan")
        result = history.get(a.scan_id or matches[-1]["id"])
        require(
            result["root"] == str(a.root),
            all(result["disk"][k] == d[k] for k in ("machine_id", "disk_id")),
        )
        return result

    if cmd == "history":
        return dict(
            history=rows,
            operations=history.ops(a.since or 90),
            storage=history.usage(cfg),
        )
    if cmd == "status":
        return dict(
            disk=d,
            native=providers.native() if a.native else {},
            warnings=history.warnings(d, cfg.settings["thresholds"], True),
        )
    if cmd == "diff":
        require(rows or (a.before and a.after))
        before = a.before or next(
            (r["id"] for r in rows if r["free"] is not None), rows[0]["id"]
        )
        after = a.after or rows[-1]["id"]
        require(before != after)
        delta = history.compare(before, after)
        delta["suggestions"] = providers.suggestions(delta["changes"])
        return delta
    if cmd == "duplicates":
        from .duplicates import duplicates

        return duplicates(
            a.root, cfg.cache, min_bytes=a.min_size or 16 * 1024**2, **fields(a, cfg)
        )
    if cmd == "large-files":
        data = latest()
        threshold = data.get("large_bytes", 100_000_000)
        return dict(
            index_min_bytes=threshold,
            files=[
                i
                for i in data["large_files"]
                if i["size_bytes"] >= (a.min_size or threshold)
            ][: a.limit],
        )
    if cmd == "plan":
        from . import safety

        if a.path:
            items = [
                dict(
                    path=str(p.expanduser().absolute()),
                    action=a.action or "trash",
                    risk="high",
                    archive_id=a.archive_id,
                    provider="duplicate" if a.keep else "target",
                    keep=str(a.keep.expanduser().absolute()) if a.keep else None,
                )
                for p in a.path
            ]
        else:
            require(not a.keep)
            snapshot = latest()
            if snapshot.get("reused_subtrees") or snapshot.get("timed_out"):
                raise ValueError(
                    "快照复用了历史结果或达到时限，请在选定目录重新扫描，或用 --path 定向预检"
                )
            items = [
                x for x in providers.candidates(snapshot, cfg) if x["action"] == "purge"
            ]
        require(all(Path(i["path"]).is_relative_to(a.root) for i in items))
        guards = providers.protected(cfg, [Path(i["path"]) for i in items])
        return safety.plan(
            cfg.state,
            items,
            protected=guards,
            archive_data=cfg.data,
            rules=cfg.rules,
            rules_digest=cfg.digest,
            target_free=a.target_free,
            target_release=a.target_release,
            details=a.details,
        )
    if cmd == "report":
        from .reporting import report

        data = latest()
        data["candidates"] = providers.candidates(data, cfg)
        if a.plan:
            from . import safety

            require(re.fullmatch("[0-9a-f]{64}", a.plan))
            data["plan"] = {
                "id": a.plan,
                "items": [
                    {k: v for k, v in i.items() if k not in ("inventory", "keep")}
                    for i in safety.read_plan(cfg.state, a.plan)["items"]
                ],
            }
        if a.plan:
            require(
                all(
                    Path(i["path"]).is_relative_to(a.root)
                    for i in data["plan"]["items"]
                )
            )
        return report(data, rows, history, cfg, a)
    if a.progress:
        print(
            json.dumps({"stage": "disk", "available_bytes": d["available_bytes"]}),
            file=sys.stderr,
            flush=True,
        )
    data = scanner.scan(a.root, a.mode, cfg.cache, **fields(a, cfg))
    data["candidates"] = providers.candidates(data, cfg)
    data["large_bytes"] = a.min_size or 100_000_000
    if a.native:
        data["native"] = providers.native()
    if a.mode == "deep":
        from .duplicates import duplicates

        data["duplicates"] = duplicates(
            a.root, cfg.cache, min_bytes=a.min_size or 16 * 1024**2, **fields(a, cfg)
        )
        if data["duplicates"]["error_count"]:
            data["complete"] = False
    key = history.add(data, a.root, a.mode)
    data["scan_id"] = key
    prev = [
        r
        for r in rows
        if r["root"] == str(a.root)
        and r["mode"] == a.mode
        and 64800 < time.time() - r["ts"] < 108000
    ]
    changes = history.compare(prev[-1]["id"], key)["changes"] if prev else []
    data["warnings"] = history.warnings(
        d, cfg.settings["thresholds"], a.notify, changes, data["directories"]
    )
    if not a.details:
        for field in ("directories", "large_files", "candidates", "errors", "skipped"):
            data[field] = data[field][: a.limit]
    return data


def main():
    os.umask(0o077)
    a = parser().parse_args()
    try:
        require(
            a.format != "html" or a.command == "report",
            not a.sanitized or a.command == "report",
        )
        result = run(a)
        output = {"schema_version": 1, "status": "ok", **result}
        if a.format in ("table", "markdown"):
            from .reporting import table

            print(table(output, a))
        else:
            print(json.dumps(output, default=str, allow_nan=False))
        return 2 if output["status"] in ("failed", "partial", "error") else 0
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        RuntimeError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as e:
        print(
            json.dumps(
                dict(schema_version=1, status="error", error=str(e)), ensure_ascii=False
            )
        )
        return 2
