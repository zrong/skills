"""面向已核实存储根的只读批量核验。"""

import json
import re
import math
from pathlib import Path

from ._inspect_worker import parts
from .inventory import require


def inspect_files(server, *, root, mount, paths, timeout=300, duration=False):
    """一个批次一次 SSH。空列表仅检查挂载和可用容量。"""
    require(server.host["platform"] in ("linux", "nas"), "需要 Linux 或 NAS")
    require(isinstance(paths, list) and len(paths) <= 256, "每批最多 256 项")
    require(1 <= timeout <= 1800, "超时范围无效")
    for absolute in (root, mount):
        require(isinstance(absolute, str) and absolute.startswith("/"), "需要绝对路径")
        parts(absolute[1:])
    require(root == mount or root.startswith(mount + "/"), "根目录超出挂载")
    for name in paths:
        require(isinstance(name, str) and len(name.encode()) <= 4096, "路径无效")
        parts(name)
    require(
        type(duration) is bool
        and (not duration or all(name.lower().endswith(".mp4") for name in paths)),
        "测时仅支持 MP4",
    )
    require(len(paths) == len(set(paths)), "重复路径")
    source = Path(__file__).with_name("_inspect_worker.py").read_text(encoding="utf-8")
    data = json.dumps(
        dict(root=root, mount=mount, paths=paths, duration=duration)
    ).encode()
    raw = server.run(
        ["python3", "-I", "-X", "utf8", "-c", source], data=data, timeout=timeout
    )
    require(len(raw) <= 8 * 1024 * 1024, "响应超限")
    report = json.loads(raw)
    items = report["items"]
    require(type(report["free_bytes"]) is int and report["free_bytes"] >= 0, "容量无效")
    require([r["path"] for r in items] == paths, "远端条目不匹配")
    for item in items:
        if item["status"] == "ok":
            fields = {"path", "status", "size_bytes", "sha256"}
            if duration:
                fields.add("duration_seconds")
                seconds = item["duration_seconds"]
                require(
                    isinstance(seconds, str)
                    and math.isfinite(float(seconds))
                    and float(seconds) > 0,
                    "时长无效",
                )
            require(
                set(item) == fields
                and type(item["size_bytes"]) is int
                and item["size_bytes"] >= 0
                and re.fullmatch("[0-9a-f]{64}", item["sha256"]),
                "核验响应无效",
            )
        else:
            require(item["status"] in ("changed", "error"), "未知结果")
            item.pop("error", None)
            require(set(item) == {"path", "status"}, "异常结果包含多余数据")
    return dict(
        schema_version=1,
        free_bytes=report["free_bytes"],
        items=items,
        complete=all(row["status"] == "ok" for row in items),
    )
