"""离线报告，不从磁盘路径生成脚本或外部资源链接。"""

import json
import uuid
import sys
from pathlib import Path


def table(data, a):
    factor = 1e9 if a.unit == "GB" else 1024**3
    lines = ["| 项目 | 值 |", "|---|---|"]

    def visit(key, value):
        if isinstance(value, dict):
            for k, v in value.items():
                visit(f"{key}.{k}" if key else k, v)
        elif isinstance(value, list):
            for i, row in enumerate(value[: a.limit]):
                visit(f"{key}[{i + 1}]", row)
        else:
            if key.endswith("_bytes") and isinstance(value, (float, int)):
                value = f"{value / factor:,.3f} {a.unit}"
            clean = json.dumps(value, ensure_ascii=False).replace("|", "\\|")
            lines.append(
                f"| {key} | {clean} |"
                if a.format == "markdown"
                else f"{key:36} {clean}"
            )

    visit("", data)
    return "\n".join(lines if a.format == "markdown" else lines[2:])


def sanitized(data):
    # 只允许展示白名单字段，匿名索引在每次报告内重新分配。
    labels = {}

    def anonymous(name):
        return labels.setdefault(name, f"项目 {len(labels) + 1:04}")

    masked = {
        k: data[k]
        for k in [
            "files",
            "directories_seen",
            "elapsed_seconds",
            "skipped_count",
            "error_count",
            "complete",
            "mode",
            "sanitized",
        ]
        if k in data
    }
    masked.update(
        disk={k: data["disk"][k] for k in ("capacity_bytes", "available_bytes")},
        scan_id="匿名",
        comparison_note=data.get("comparison_note", ""),
        history=[
            {k: r.get(k) for k in ("ts", "free", "capacity", "origin")}
            for r in data["history"]
        ],
        operations=data["operations"],
        services=[],
        duplicates={"groups": []},
        plan=None,
    )
    for key in ("directories", "large_files", "changes", "candidates"):
        masked[key] = [
            dict(
                path=anonymous(r["path"]),
                **{
                    k: r[k]
                    for k in (
                        "allocated_bytes",
                        "growth_bytes",
                        "size_bytes",
                        "provider",
                        "risk",
                        "action",
                        "cost",
                    )
                    if k in r
                },
            )
            for r in data.get(key, [])
        ]
    if "duplicates" not in data:
        masked.pop("duplicates")
    for g in data.get("duplicates", {}).get("groups", []):
        masked["duplicates"]["groups"].append(
            dict(
                paths=[anonymous(p) for p in g["paths"]],
                redundant_bytes=g["redundant_bytes"],
            )
        )
    return masked


def write_report(data, path):
    template = Path(__file__).with_name("dashboard.html").read_text()
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False).replace(
        "<", r"\u003c"
    )
    with path.open("x", encoding="utf-8") as out:
        out.write(template.replace("__DISK_DATA__", encoded))
    return {
        "report": str(path),
        "sanitized": data["sanitized"],
        "scan_id": data.get("scan_id"),
    }


def report(data, rows, history, cfg, a):
    matches = [
        r for r in rows if r["root"] == str(a.root) and r["mode"] == data["mode"]
    ]
    key = a.scan_id or matches[-1]["id"]
    data["scan_id"] = key
    data["history"] = [r for r in rows if r["free"] is not None]
    data["sanitized"] = a.sanitized
    data["changes"] = []
    data["operations"] = [
        dict(
            ts=o["ts"], kind=o["kind"], released_bytes=o["result"].get("released_bytes")
        )
        for o in history.ops(90)
    ]
    for i, r in enumerate(matches):
        if r["id"] == key and i:
            try:
                data["changes"] = history.compare(matches[i - 1]["id"], key)["changes"]
            except ValueError:
                pass

    data.setdefault("plan", None)
    if not data["changes"]:
        prior = next(
            (r for r in rows if r["mode"] == "baseline" and r["root"] == str(a.root)),
            None,
        )
        if prior and data["mode"] == "full":
            data["changes"] = history.compare(prior["id"], key)["changes"]
            data["comparison_note"] = (
                "目录变化基于导入的清理前历史约数。目录可能重叠，不可相加。"
            )
    data["services"] = []
    if sys.platform == "darwin" and not a.sanitized:
        from .processes import audit

        try:
            data["services"] = [
                {k: s.get(k) for k in ("pid", "kind", "name")}
                for s in audit()["services"]
            ]
        except (ValueError, OSError):
            data["service_error"] = True
    if a.sanitized:
        data = sanitized(data)
    if a.format != "html":
        return data
    base = cfg.data if a.save else Path.cwd()
    folder = base / "reports" if a.save else base / "outputs/disk-cleaner"
    if folder.resolve() != folder:
        raise ValueError("报告目录不能经由软链")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return write_report(data, folder / ("audit-" + uuid.uuid4().hex[:12] + ".html"))
