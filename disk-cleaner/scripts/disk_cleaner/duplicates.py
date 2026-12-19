"""同卷重复检测，忽略多链接文件，不推导授权。"""

import hashlib
import os
import sqlite3
import stat
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .scanner import Walk, _locked_scan
from .platforms import disk


def _identity(s):
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _digest(args):
    path, identity, sampled = args
    try:
        if os.path.realpath(path) != path:
            raise ValueError("路径身份变化")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb", buffering=0) as f:
            s = os.fstat(fd)
            if (
                not stat.S_ISREG(s.st_mode)
                or _identity(s) != identity
                or s.st_nlink != 1
            ):
                raise ValueError("文件身份变化")
            if sampled:
                h = hashlib.sha256()
                for pos in (0, s.st_size // 2, max(0, s.st_size - 65536)):
                    f.seek(pos)
                    h.update(f.read(65536))
            else:
                h = hashlib.file_digest(f, "sha256")
            if _identity(os.fstat(fd)) != identity:
                raise ValueError("校验期间文件变化")
            return h.hexdigest(), None
    except (OSError, ValueError) as exc:
        return None, str(exc)


def duplicates(root, cache, **options):
    cache = Path(cache)
    progress = options.get("progress")
    walk = Walk(root, cache, options.get("exclude", ()), progress)
    info = disk(walk.source)
    with _locked_scan(walk, cache, options, info, quick=True):
        return _run(cache, progress, walk, info["disk_id"], options)


def _run(cache, progress, walk, volume, options):
    minimum = int(options.get("min_bytes", 16 * 1024**2))
    if minimum < 1:
        raise ValueError("重复检测阈值必须为正")
    if not walk.permitted_root(walk.root):
        raise ValueError("不扫描受限目录")
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_path = cache / "hashes.sqlite3"
    if db_path.is_symlink() or cache.is_symlink():
        raise ValueError("哈希缓存不能为链接")
    db_path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(db_path)
    sizes = defaultdict(list)
    count = reused = 0
    groups = []

    def collect(path, s):
        nonlocal count
        if s.st_size >= minimum and s.st_nlink == 1:
            if count >= 150000:
                if count == 150000:
                    walk.note(path, "候选超过十五万，缩小扫描范围或提高大小阈值", True)
            else:
                sizes[s.st_size].append((path, _identity(s), s.st_blocks * 512))
            count += 1

    def refine(buckets, sampled):
        nonlocal reused
        out = defaultdict(list)
        pending = []
        for items in buckets.values():
            if len(items) < 2:
                continue
            for row in items:
                path, identity, allocated = row
                key = repr((volume, identity, sampled))
                match = db.execute(
                    "SELECT digest FROM hashes WHERE key=?", (key,)
                ).fetchone()
                if match:
                    out[match[0]].append(row)
                    reused += 1
                else:
                    pending.append((key, row))
        with ThreadPoolExecutor(max_workers=2) as pool:
            for start in range(0, len(pending), 32):
                chunk = pending[start : start + 32]
                args = [(walk.target(row[0]), row[1], sampled) for _, row in chunk]
                for (key, row), (digest, error) in zip(chunk, pool.map(_digest, args)):
                    if error:
                        walk.note(row[0], error, True)
                        continue
                    out[digest].append(row)
                    db.execute(
                        "INSERT OR REPLACE INTO hashes VALUES(?,?,?)",
                        (key, digest, time.time()),
                    )
                db.commit()
                if progress:
                    progress(
                        {
                            "stage": "sample" if sampled else "sha256",
                            "processed": start + len(chunk),
                            "total": len(pending),
                        }
                    )
        return out

    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS hashes(key TEXT PRIMARY KEY,digest TEXT,created REAL)"
        )
        db.execute("DELETE FROM hashes WHERE created < ?", (time.time() - 90 * 86400,))
        db.commit()
        walk.traverse(walk.root, 0, lambda *args: None, collect)
        for digest, rows in refine(refine(sizes, True), False).items():
            if len(rows) < 2:
                continue
            valid = []
            for path, identity, allocated in rows:
                try:
                    if _identity(os.lstat(walk.target(path))) == identity:
                        valid.append((path, identity, allocated))
                except OSError as exc:
                    walk.note(path, exc, True)
            if len(valid) > 1:
                sizes_allocated = [r[2] for r in valid]
                groups.append(
                    {
                        "paths": sorted(r[0] for r in valid),
                        "sha256": digest,
                        "size_bytes": valid[0][1][2],
                        "redundant_bytes": sum(sizes_allocated) - min(sizes_allocated),
                    }
                )
    finally:
        db.close()
    groups.sort(key=lambda g: g["redundant_bytes"], reverse=True)
    return dict(
        **walk.data,
        groups=groups,
        candidates=count,
        cache_hits=reused,
        redundant_bytes=sum(g["redundant_bytes"] for g in groups),
        elapsed_seconds=round(time.monotonic() - walk.started, 3),
    )
