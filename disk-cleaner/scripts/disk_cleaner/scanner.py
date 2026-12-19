"""只读扫描。绝不把历史目录统计用作删除清单。"""

from __future__ import annotations

import fnmatch
import heapq
import hashlib
import json
import sqlite3
import contextlib

import os
import stat
import sys

if sys.platform != "win32":
    import fcntl
import time
from pathlib import Path

from .platforms import disk, mounts

CLOUD = ("/Library/CloudStorage", "/Library/Mobile Documents", "/.Trash/CloudDocs")
DEFAULT = (
    "Library/Caches",
    ".cache",
    ".npm",
    "Downloads",
    "Library/Logs",
    ".codex/sessions",
)


def _excluded(path, excluded):
    return (
        path in excluded
        or path.endswith(CLOUD)
        or path.endswith(".icloud")
        or "/.timemachine/" in path
        or path.endswith("/.timemachine")
    )


class Walk:
    def __init__(self, root, cache, exclude=(), progress=None, deadline=None):
        if sys.platform == "win32":
            raise ValueError("Windows 尚未验证扫描支持")
        root = Path(os.path.abspath(root))
        if sys.platform == "darwin" and root.is_relative_to("/System/Volumes/Data"):
            root = Path("/") / root.relative_to("/System/Volumes/Data")
        if sys.platform == "darwin" and root.parts[1:2] in {
            ("var",),
            ("tmp",),
            ("etc",),
        }:
            root = Path("/private") / root.relative_to("/")
        self.root = str(root)
        self.source = str(root)
        if sys.platform == "darwin" and str(root) == "/":
            self.source = "/System/Volumes/Data"
        self.excluded = mounts() | {
            "/Volumes",
            "/Network",
            "/dev",
            "/proc",
            "/sys",
            str(Path(cache).absolute()),
        }
        self.patterns = []
        for item in exclude:
            value = os.path.expanduser(str(item))
            if any(t in value for t in "*?["):
                self.patterns.append(value)
            else:
                self.excluded.add(os.path.abspath(value))
        if self.root != "/" and any(
            _excluded(str(parent), self.excluded)
            for parent in (root, *root.parents)
            if str(parent) != "/"
        ):
            raise ValueError("扫描根位于云盘、挂载点或排除项中")
        self.checkpoint = None
        self.device = os.lstat(self.source).st_dev
        self.links = set()
        self.progress = progress
        self.started = self.last = time.monotonic()
        self.deadline = deadline
        self.data = dict(
            errors=[],
            skipped=[],
            error_count=0,
            skipped_count=0,
            files=0,
            hardlinks=0,
            timed_out=False,
            directories_seen=0,
        )

    def note(self, path, reason, error=False):
        key = "errors" if error else "skipped"
        self.data["error_count" if error else "skipped_count"] += 1
        if len(self.data[key]) < 100:
            self.data[key].append({"path": path, "reason": str(reason)})

    def target(self, path):
        return (
            self.source + path.rstrip("/")
            if self.root == "/" and self.source != "/"
            else path
        )

    def allowed(self, path):
        return not (
            _excluded(path, self.excluded)
            or self.patterns
            and any(fnmatch.fnmatchcase(path, pat) for pat in self.patterns)
        )

    def permitted_root(self, path):
        parts = [Path(path), *Path(path).parents]
        return all(self.allowed(str(p)) for p in parts if str(p) != "/") and (
            path == "/" or os.path.realpath(path) == path
        )

    def traverse(self, path, depth, directory, file, parent=None, entry_stat=None):
        now = time.monotonic()
        if self.deadline and now - self.started >= self.deadline:
            self.data["timed_out"] = True
            return 0, 0, 0
        if self.progress and now - self.last >= 1:
            self.last = now
            self.progress(
                dict(
                    files=self.data["files"],
                    path=path,
                    elapsed_seconds=round(now - self.started, 2),
                )
            )
        if depth >= 400:
            self.note(path, "超过安全递归深度", True)
            return 0, 0, 0
        if self.checkpoint and depth in (4, 6, 8, 10) and entry_stat is not None:
            return self.checkpoint.chunk(
                self, path, depth, directory, file, parent, entry_stat
            )
        size = count = logical = 0
        try:
            fd = os.open(
                self.target(path) if parent is None else os.path.basename(path),
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=parent,
            )
        except OSError as exc:
            self.note(path, exc, True)
            return 0, 0, 0
        try:
            if os.fstat(fd).st_dev != self.device:
                self.note(path, "跨设备")
                return 0, 0, 0
            self.data["directories_seen"] += 1
            prefix = path.rstrip("/") + "/"
            with os.scandir(fd) as entries:
                for entry in entries:
                    p = prefix + entry.name
                    if entry.is_symlink():
                        continue
                    if (
                        count % 1024 == 1023
                        and self.deadline
                        and time.monotonic() - self.started >= self.deadline
                    ):
                        self.data["timed_out"] = True
                        break
                    if not self.allowed(p) or (
                        not entry.name.isascii()
                        and any(0xDC80 <= ord(c) <= 0xDCFF for c in entry.name)
                    ):
                        self.note(p, "挂载点、云盘或已排除路径")
                        continue
                    try:
                        s = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        self.note(p, exc, True)
                        continue
                    if (
                        s.st_dev != self.device
                        or getattr(s, "st_flags", 0) & 0x40000000
                    ):
                        self.note(p, "跨设备或未下载")
                        continue
                    if stat.S_ISDIR(s.st_mode):
                        a, b, c = self.traverse(p, depth + 1, directory, file, fd, s)
                        size += a
                        count += b
                        logical += c
                        if self.data["timed_out"]:
                            break
                    elif stat.S_ISREG(s.st_mode):
                        if s.st_nlink > 1:
                            if s.st_ino in self.links:
                                self.data["hardlinks"] += 1
                                continue
                            if len(self.links) >= 1500000:
                                self.note(
                                    p,
                                    "硬链接索引超过内存限制，跳过其余多链接对象",
                                    True,
                                )
                                continue
                            self.links.add(s.st_ino)
                        size += s.st_blocks * 512
                        logical += s.st_size
                        count += 1
                        self.data["files"] += 1
                        file(p, s)
        except OSError as exc:
            self.note(path, exc, True)
        finally:
            os.close(fd)
        directory(path, depth, size, count, logical)
        return size, count, logical


class _Checkpoint:
    """恢复至已完成的分层子树；命中部分明确标注为历史样本。"""

    def __init__(self, db, reuse):
        self.db = db
        self.reuse = reuse
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS chunks(path TEXT PRIMARY KEY, inode TEXT, saved REAL, payload TEXT)"
        )
        self.db.execute("DELETE FROM chunks WHERE saved < ?", (time.time() - 3600,))
        if not reuse:
            self.db.execute("DELETE FROM chunks")
        self.db.commit()

        self.paths = {p for (p,) in self.db.execute("SELECT path FROM chunks")}

    def chunk(self, walk, path, depth, directory, file, parent, s):
        identity = repr((s.st_dev, s.st_ino, s.st_ctime_ns))
        if self.reuse and path in self.paths:
            hit = self.db.execute(
                "SELECT payload FROM chunks WHERE path=? AND inode=?", (path, identity)
            ).fetchone()
            if hit:
                stats, dirs, large, seen = json.loads(hit[0])
                walk.data["files"] += stats[1]
                walk.data["reused_subtrees"] += 1
                walk.data["directories_seen"] += seen
                walk.data["cached_files"] += stats[1]
                walk.data["cached_directories"] += seen
                walk.cached_roots.add(path)
                for row in dirs:
                    walk.add_dir(tuple(row))
                for row in large:
                    walk.add_large(tuple(row))
                return stats
        a, b = walk.data["error_count"], walk.data["skipped_count"]
        nlinks = len(walk.links) + walk.data["hardlinks"]
        before = walk.data["directories_seen"]
        earlier = walk.data["reused_subtrees"]
        walk.chunks.append(([], []))
        try:
            result = walk.traverse(path, depth, directory, file, parent)
            if (
                not walk.data["timed_out"]
                and result[1] >= 500
                and earlier == walk.data["reused_subtrees"]
                and a == walk.data["error_count"]
                and b == walk.data["skipped_count"]
                and nlinks == len(walk.links) + walk.data["hardlinks"]
            ):
                with self.db:
                    self.db.execute(
                        "INSERT OR REPLACE INTO chunks VALUES(?,?,?,?)",
                        (
                            path,
                            identity,
                            time.time(),
                            json.dumps(
                                [
                                    result,
                                    *walk.chunks[-1],
                                    walk.data["directories_seen"] - before,
                                ]
                            ),
                        ),
                    )
            return result
        finally:
            walk.chunks.pop()


@contextlib.contextmanager
def _locked_scan(walk, cache, options, info, quick):
    if quick and walk.deadline == 3:
        yield
        return
    cache = Path(cache) / "scan"
    if cache.is_symlink() or cache.parent.is_symlink():
        raise ValueError("扫描缓存不能是符号链接")
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = os.open(
        cache / (info["disk_id"] + ".lock"),
        os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW,
        0o600,
    )
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("本卷已有扫描正在进行") from error
        if quick:
            yield
            return
        if not options.get("resume") and not options.get("checkpoint", True):
            yield
            return
        key = repr(
            (
                "v2",
                walk.root,
                info["disk_id"],
                info["machine_id"],
                walk.patterns,
                sorted(walk.excluded),
                options.get("large_bytes"),
                options.get("max_depth"),
            )
        )
        db_path = cache / (hashlib.sha256(key.encode()).hexdigest() + ".sqlite3")
        if db_path.is_symlink():
            raise ValueError("扫描索引不能是符号链接")
        with contextlib.closing(sqlite3.connect(db_path)) as db:
            walk.checkpoint = _Checkpoint(db, options.get("resume"))
            yield
    finally:
        os.close(lock)


def scan(root, mode, cache, **options):
    if mode not in {"quick", "full", "deep", "emergency", "incremental"}:
        raise ValueError("未知扫描模式")
    quick = mode in {"quick", "emergency"}
    default_timeout = 3 if mode == "emergency" else 12 if quick else None
    walk = Walk(
        root,
        cache,
        options.get("exclude", ()),
        options.get("progress"),
        options.get("timeout", default_timeout),
    )
    info = disk(walk.source)
    large, dirs = [], []
    threshold = options.get("large_bytes", 100_000_000)
    depth_limit = options.get("max_depth", 8)

    def keep(rows, entry, limit):
        if len(rows) < limit:
            heapq.heappush(rows, entry)
        else:
            heapq.heappushpop(rows, entry)

    def file(path, s):
        if s.st_size >= threshold:
            row = (s.st_blocks * 512, path, s.st_size, s.st_mtime)
            walk.add_large(row)
            for chunk in walk.chunks:
                keep(chunk[1], row, 2000)

    def directory(path, depth, size, count, logical):
        if depth <= depth_limit:
            row = (size, path, count, logical)
            walk.add_dir(row)
            for chunk in walk.chunks:
                keep(chunk[0], row, 10000)

    walk.data["reused_subtrees"] = 0
    walk.chunks = []
    walk.cached_roots = set()
    walk.data.update(cached_files=0, cached_directories=0)
    walk.add_large = lambda row: keep(large, row, 2000)
    walk.add_dir = lambda row: keep(dirs, row, 10000)
    targets = [walk.root]
    if quick:
        targets = options.get("quick_paths") or []
        if not targets and walk.root in ("/", str(Path.home())):
            targets = [str(Path.home() / sub) for sub in DEFAULT]
        targets = sorted(
            set(os.path.abspath(os.path.expanduser(str(p))) for p in targets)
        ) or [walk.root]
    seen = []
    if mode == "incremental":
        options["resume"] = True
    with _locked_scan(walk, cache, options, info, quick):
        for path in targets:
            if not Path(path).is_relative_to(walk.root) or any(
                Path(path).is_relative_to(p) for p in seen
            ):
                continue
            if not walk.permitted_root(path):
                walk.note(path, "排除的根目录")
                continue
            if quick and not os.path.isdir(path):
                continue
            seen.append(path)
            walk.traverse(path, 0, directory, file)
            if walk.data["timed_out"]:
                break
    walk.data["live_files"] = walk.data["files"] - walk.data["cached_files"]
    walk.data["live_directories"] = (
        walk.data["directories_seen"] - walk.data["cached_directories"]
    )
    return dict(
        **walk.data,
        reused_paths=sorted(walk.cached_roots)[:100],
        disk=info,
        root=walk.root,
        mode=mode,
        elapsed_seconds=round(time.monotonic() - walk.started, 3),
        complete=not (
            quick
            or not seen
            or walk.data["error_count"]
            or walk.data["timed_out"]
            or walk.data["reused_subtrees"]
        ),
        directories=[
            dict(path=p, allocated_bytes=a, files=f, size_bytes=logical)
            for a, p, f, logical in sorted(dirs, reverse=True)
        ],
        large_files=[
            dict(path=p, allocated_bytes=a, size_bytes=logical, mtime=m)
            for a, p, logical, m in sorted(large, reverse=True)
        ],
    )
