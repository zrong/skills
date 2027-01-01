"""Quantum 只读清单。索引大小不能用作内容证据。"""

from __future__ import annotations

import fnmatch
import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast

import httpx

from .filebrowser import FileBrowserClient, FileBrowserError, normalize_remote_path

type Row = dict[str, object]


def inventory(
    client: FileBrowserClient,
    path: str,
    recursive: bool,
    pattern: str,
    checksum: str | None,
    workers: int,
) -> Row:
    if checksum not in (None, "sha256") or not 1 <= workers <= 8:
        raise FileBrowserError("摘要须为 sha256。并发数须为 1 到 8")
    root = normalize_remote_path(path)
    pending = [""]
    files: dict[str, object] = {}
    while pending:
        prefix = pending.pop()
        listing = client.info(root.rstrip("/") + "/" + prefix)
        if listing.get("type") != "directory" and not {"files", "folders"}.intersection(listing):
            raise FileBrowserError("目录响应无效")
        seen: set[str] = set()
        for key in ("folders", "files"):
            entries = listing.get(key, [])
            if not isinstance(entries, list):
                raise FileBrowserError("目录列表无效")
            for raw in cast(list[object], entries):
                if not isinstance(raw, dict):
                    raise FileBrowserError("目录条目无效")
                entry = cast(Row, raw)
                name = entry.get("name")
                if not isinstance(name, str):
                    raise FileBrowserError("缺失文件名")
                if key == "folders":
                    name = name.removesuffix("/")
                folded = unicodedata.normalize("NFC", name).casefold()
                if (
                    name in ("", ".", "..")
                    or "/" in name
                    or "\\" in name
                    or name != name.strip()
                    or "\x00" in name
                    or folded in seen
                ):
                    raise FileBrowserError(f"目录文件名冲突或无效 {prefix}{name!r}")
                seen.add(folded)
                rel = prefix + name
                if key == "folders":
                    if recursive:
                        pending.append(rel + "/")
                elif fnmatch.fnmatchcase(name, pattern):
                    files[rel] = entry.get("size")

    def inspect(rel: str) -> Row:
        row: Row = {"path": rel, "indexed_size": files[rel], "status": "ok"}
        if checksum:
            try:
                row["sha256"] = client.checksum(root.rstrip("/") + "/" + rel)
            except FileBrowserError as exc:
                row.update(status="error", error=str(exc))
            except httpx.HTTPError as exc:
                row.update(status="error", error=type(exc).__name__)
        return row

    with ThreadPoolExecutor(workers) as pool:
        items = list(pool.map(inspect, sorted(files)))
    return {
        "schema_version": 1,
        "source": client.config.name,
        "root": root,
        "recursive": recursive,
        "pattern": pattern,
        "items": items,
        "complete": all(row["status"] == "ok" for row in items),
    }


def _read(path: Path) -> tuple[tuple[bool, str], dict[str, str | None]]:
    try:
        payload: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FileBrowserError("清单不可读") from exc
    if not isinstance(payload, dict):
        raise FileBrowserError("清单无效")
    data = cast(Row, payload)
    if data.get("schema_version") != 1 or data.get("complete") is not True:
        raise FileBrowserError("需要完整的版本 1 清单")
    recursive, pattern, items = data.get("recursive"), data.get("pattern"), data.get("items")
    if (
        not isinstance(recursive, bool)
        or not isinstance(pattern, str)
        or not isinstance(items, list)
    ):
        raise FileBrowserError("清单缺少范围或条目")
    result: dict[str, str | None] = {}
    for raw in cast(list[object], items):
        if not isinstance(raw, dict):
            raise FileBrowserError("清单条目无效")
        item = cast(Row, raw)
        if item.get("status") != "ok":
            raise FileBrowserError("清单条目无效")
        name, sha = item.get("path"), item.get("sha256")
        if not isinstance(name, str) or not name or name in result:
            raise FileBrowserError("清单路径无效或重复")
        result[name] = sha if isinstance(sha, str) and re.fullmatch("[0-9a-f]{64}", sha) else None
    return (recursive, pattern), result


def diff(left: Path, right: Path) -> Row:
    scope, a = _read(left)
    other, b = _read(right)
    if scope != other:
        raise FileBrowserError("清单过滤范围不同")
    groups: dict[str, list[str]] = {
        k: [] for k in ("left_only", "right_only", "same", "different", "unknown")
    }
    for name in sorted(a.keys() | b.keys()):
        if name not in a:
            key = "right_only"
        elif name not in b:
            key = "left_only"
        elif not a[name] or not b[name]:
            key = "unknown"
        else:
            key = "same" if a[name] == b[name] else "different"
        groups[key].append(name)
    return {"schema_version": 1, "equal": len(groups["same"]) == len(a) == len(b), **groups}
