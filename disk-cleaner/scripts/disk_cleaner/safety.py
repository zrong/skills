"""以用户确认的内容摘要为边界，按项复核、执行和记账。"""

import contextlib
import ctypes
import fnmatch
import hashlib
import json
from itertools import islice
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import unicodedata

_MAX_RECORDS = 100_000
_MAX_NAMES = 12 * 1024 * 1024
_DIR = os.O_DIRECTORY | os.O_NOFOLLOW
_FORBID = {
    ".ssh",
    ".aws",
    ".azure",
    ".gnupg-private",
    "pgdata",
    "postgresql",
    "mysql",
    "mongodb",
    "pg_version",
    "ibdata1",
    "agent_config.toml",
    "login.keychain",
    ".gnupg",
    ".git",
    ".hg",
    ".svn",
    ".env",
    ".kube",
    "keychains",
    "mobile documents",
    "cloudstorage",
    ".trash",
    "disk-cleaner",
    "passwords",
    "group containers",
    "containers",
    "messages",
    "mail",
    ".docker",
    ".codex",
    ".agents",
    "launchagents",
    "application support",
    "safari",
    ".gitmodules",
}
_SUFFIX = (
    ".key",
    ".pem",
    ".db",
    ".ibd",
    ".mdb",
    ".vdi",
    ".vhd",
    ".vhdx",
    ".pvm",
    ".hdd",
    ".ppk",
    ".p8",
    ".keystore",
    ".sqlite",
    ".sqlite3",
    ".qcow2",
    ".vmdk",
    ".p12",
    ".pfx",
    ".photoslibrary",
    ".imovielibrary",
    ".vmwarevm",
    ".kdbx",
    ".raw",
    ".sparsebundle",
    ".app",
    ".keychain-db",
    ".git",
    ".sparseimage",
)


def _require(cond, reason):
    if not cond:
        raise ValueError(reason)


def _private(path):
    path.mkdir(mode=0o700, exist_ok=True, parents=True)
    s = path.lstat()
    _require(
        stat.S_ISDIR(s.st_mode)
        and s.st_uid == os.getuid()
        and not s.st_mode & 0o022
        and path.absolute() == path.resolve(),
        "状态目录不安全",
    )
    return path


@contextlib.contextmanager
def lock(state):
    import fcntl

    _require(not os.geteuid() == 0, "禁止以管理员执行")
    directory = _private(Path(state).absolute() / "plans")
    fd = os.open(directory, _DIR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield directory
    finally:
        os.close(fd)


def _signature(s):
    return [
        s.st_dev,
        s.st_ino,
        s.st_mode,
        s.st_size,
        s.st_mtime_ns,
        s.st_ctime_ns,
        s.st_nlink,
    ]


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _bytes(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def _fold(value):
    return unicodedata.normalize("NFC", str(value).casefold())


def _check_name(n):
    n = _fold(n)
    _require(
        n not in _FORBID
        and not n.endswith(_SUFFIX)
        and not n.startswith((".env.", "id_rsa", "id_ed25519"))
        and not n.endswith(("-wal", "-shm", "-journal"))
        and n not in {"credentials", ".netrc", ".npmrc"},
        "存在敏感或受保护内容",
    )


def _protect(path, protected, deleting=True):
    home = Path.home().resolve()
    _require(
        home in path.parents and path == path.resolve(strict=True), "路径越界或包含链接"
    )
    _require(
        path not in Path.cwd().parents
        and path != Path.cwd()
        and path
        not in (
            home / "Library",
            home / "Documents",
            home / "Desktop",
            home / "Downloads",
            home / "Pictures",
            home / "Movies",
            home / ".config",
            home / ".local",
        ),
        "关键目录",
    )
    actual = Path(_fold(path))
    for p in protected:
        p = Path(_fold(p))
        _require(
            actual != p and p not in actual.parents and actual not in p.parents,
            "命中保护路径",
        )
    for p in [path, *path.parents]:
        if p == home:
            break
        with os.scandir(p.parent) as entries:
            _require(
                any(p.name == e.name for e in entries), "目录名称大小写或编码不一致"
            )
        _check_name(p.name.lower())
        _require(
            not p.is_mount() and p.stat().st_uid == os.getuid(), "挂载点或其他用户"
        )
        if deleting and p != path and (p / ".git").exists():
            # 忽略文件仍需通过后续检查，禁止执行仓库钩子。
            proc = subprocess.run(
                [
                    "/usr/bin/git",
                    "-c",
                    "core.fsmonitor=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-C",
                    str(p),
                    "check-ignore",
                    "-q",
                    "--",
                    str(path.relative_to(p)),
                ],
                env={
                    "HOME": str(home),
                    "PATH": "/usr/bin:/bin",
                    "GIT_OPTIONAL_LOCKS": "0",
                },
                capture_output=True,
                timeout=10,
            )
            _require(proc.returncode == 0, "Git 非忽略文件或未跟踪源码")
            tracked = subprocess.run(
                [
                    "/usr/bin/git",
                    "-c",
                    "core.fsmonitor=false",
                    "-C",
                    str(p),
                    "ls-files",
                    "--",
                    str(path.relative_to(p)),
                ],
                capture_output=True,
                timeout=10,
                env={
                    "HOME": str(home),
                    "PATH": "/usr/bin:/bin",
                    "GIT_LITERAL_PATHSPECS": "1",
                    "GIT_OPTIONAL_LOCKS": "0",
                },
            )
            _require(
                tracked.returncode == 0 and not tracked.stdout, "存在 Git 已跟踪文件"
            )


def _check_rules(p, rules):
    for rule in rules:
        pattern = _fold(os.path.expanduser(rule["pattern"]))
        if not fnmatch.fnmatchcase(_fold(p), pattern):
            continue
        _require(
            rule.get("action") not in ("protect", "ignore")
            and not rule.get("protect_accepted"),
            "路径命中保护或验收规则",
        )
        count = int(rule.get("keep_latest", 0))
        if count > 0:
            siblings = [
                v for v in p.parent.iterdir() if fnmatch.fnmatchcase(_fold(v), pattern)
            ]
            newer = sum(v.lstat().st_mtime_ns > p.lstat().st_mtime_ns for v in siblings)
            _require(newer >= count, "保留最近版本")
        if rule.get("keep_days"):
            _require(
                p.lstat().st_mtime < time.time() - 86400 * rule["keep_days"],
                "仍在保留期",
            )


def _snapshot(path, protected, rules, limits=None):
    limits = limits if limits is not None else [_MAX_RECORDS, _MAX_NAMES]
    _protect(path, protected)
    for parent in path.parents:
        _check_rules(parent, rules)
    records = []
    allocated = 0
    device = path.stat().st_dev

    def visit(p):
        nonlocal allocated
        relative = str(p.relative_to(path))
        limits[0] -= 1
        limits[1] -= len(_bytes(relative))
        _require(min(limits) >= 0, "清单过大，请分批选择子目录")
        s = p.lstat()
        _check_rules(p, rules)
        _require(not getattr(s, "st_flags", 0) & 0x40000000, "云端占位文件")
        n = p.name.lower()
        _check_name(n)
        _require(s.st_dev == device and s.st_uid == os.getuid(), "跨卷或其他用户")
        if stat.S_ISDIR(s.st_mode):
            _require(not p.is_mount(), "存在挂载点")
            with os.scandir(p) as entries:
                names = sorted(e.name for e in islice(entries, limits[0] + 1))
            _require(len(names) <= limits[0], "目录过大，请分批处理")
            for name in names:
                visit(p / name)
        else:
            _require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "链接或特殊文件")
        records.append([relative, _signature(s)])
        allocated += s.st_blocks * 512

    visit(path)
    return records, allocated


def _same(path, keep, protected):
    _protect(keep, protected, False)
    _require(
        path.is_file() and keep.is_file() and not keep.samefile(path),
        "缺少独立保留副本",
    )
    with path.open("rb") as src, keep.open("rb") as dst:
        digest = hashlib.file_digest(src, "sha256").hexdigest()
        _require(
            hashlib.file_digest(dst, "sha256").hexdigest() == digest, "保留副本内容不符"
        )
        return [str(keep), _signature(os.fstat(dst.fileno())), digest]


def _label(i):
    return (_label(i // 26 - 1) if i >= 26 else "") + chr(65 + i % 26)


def _guards(state, protected):
    return [
        Path(p).expanduser().resolve()
        for p in (state, Path(__file__).resolve().parents[2], *protected)
    ]


def _summary(item, details):
    data = {k: v for k, v in item.items() if k != "inventory"}
    if details:
        data["paths"] = [
            str(Path(item["path"]) / name) for name, _ in item["inventory"]
        ]
    return data


def plan(
    state,
    candidates,
    *,
    target_free=0,
    target_release=0,
    protected=(),
    rules_digest="",
    details=False,
    rules=(),
    archive_data=None,
):
    guards = _guards(state, protected)
    items, skipped, seen = [], [], []
    capacity = [_MAX_RECORDS, _MAX_NAMES]
    with lock(state) as store:
        for candidate in candidates:
            path = Path(candidate["path"]).expanduser().absolute()
            try:
                action = candidate.get("action", "trash")
                risk = candidate.get("risk", "high")
                _require(
                    not candidate.get("protected")
                    and action in {"purge", "trash"}
                    and risk in {"low", "medium", "high"},
                    "受保护或不支持精确执行",
                )
                _require(
                    not any(
                        path == p or p in path.parents or path in p.parents
                        for p in seen
                    ),
                    "计划项范围重叠",
                )
                available = list(capacity)
                inventory, allocated = _snapshot(path, guards, rules, available)
                proof = candidate.get("archive_id")
                if proof:
                    from .archive import check_copy

                    _require(
                        len(candidates) == 1 and risk == "high", "归档清理必须单项授权"
                    )
                    check_copy(archive_data, proof, path, guards)
                keep = candidate.get("keep")
                if keep:
                    keep = _same(path, Path(keep).expanduser().absolute(), guards)
                _require(
                    candidate.get("provider") not in {"duplicate", "duplicates"}
                    or keep,
                    "缺少保留副本",
                )
                capacity = available
                seen.append(path)
                items.append(
                    dict(
                        id=_label(len(items)),
                        path=str(path),
                        action=action,
                        risk=risk,
                        provider=candidate.get("provider", "generic"),
                        archive_id=proof,
                        keep=keep,
                        files=sum(stat.S_ISREG(s[2]) for _, s in inventory),
                        allocated_bytes=allocated,
                        inventory=inventory,
                    )
                )
            except (
                OSError,
                ValueError,
                subprocess.SubprocessError,
                RecursionError,
            ) as error:
                skipped.append({"path": str(path), "reason": str(error)})
        for item in items:
            if item["keep"]:
                copy = Path(item["keep"][0])
                _require(
                    not any(p == copy or p in copy.parents for p in seen),
                    "计划会删除保留副本",
                )
        now = time.time()
        data = dict(
            created=now,
            expires=now + 86400,
            items=items,
            rules_digest=rules_digest,
            rules=_digest(_bytes(rules)),
            target_free=target_free or 0,
            target_release=target_release or 0,
        )
        raw = _bytes(data)
        _require(len(raw) < 48 * 1024 * 1024, "计划文件过大")
        plan_id = _digest(raw)
        with os.fdopen(
            os.open(store / plan_id, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
        ) as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
    return {
        **data,
        "status": "planned",
        "plan_id": plan_id,
        "skipped": skipped,
        "items": [_summary(i, details) for i in items],
    }


def _select(items, selection):
    ids = [item["id"] for item in items]
    selected = set()
    for token in selection.upper().split(","):
        token = token.strip()
        if token == "ALL":
            selected.update(i["id"] for i in items if i["risk"] != "high")
        elif "-" in token:
            a, b = token.split("-", 1)
            _require(
                a in ids and b in ids and ids.index(a) <= ids.index(b), "编号范围无效"
            )
            for i in items[ids.index(a) : ids.index(b) + 1]:
                _require(i["risk"] != "high", "高风险项目必须单列")
                selected.add(i["id"])
        else:
            _require(token in ids, "未知计划项")
            selected.add(token)
    return [i for i in items if i["id"] in selected]


def _check_busy(inventory):
    # 直接匹配设备和 inode，不依赖 lsof 对换行、Unicode 和路径别名的转义格式。
    command = "/usr/sbin/lsof" if sys.platform == "darwin" else "/usr/bin/lsof"
    data = subprocess.run(
        [command, "-w", "-nP", "-FDi"], capture_output=True, check=True, timeout=12
    ).stdout
    candidates = {(s[0], s[1]) for _, s in inventory}
    device = inode = None
    for line in data.splitlines():
        if line.startswith((b"p", b"f")):
            device = inode = None
        elif line.startswith(b"D"):
            device = int(line[1:], 16)
        elif line.startswith(b"i"):
            inode = int(line[1:])
        _require((device, inode) not in candidates, "存在使用中的文件")


@contextlib.contextmanager
def _open_parent(path):
    fd = os.open("/", _DIR)
    try:
        for component in path.parent.parts[1:]:
            nxt = os.open(component, _DIR, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd
    finally:
        os.close(fd)


def _apply(path, item, trash):
    # 仅处理已冻结的条目，父目录最后删除。新增条目使 rmdir 失败。
    records = item["inventory"]
    for name, expected in records[-1:] if trash else records:
        obj = path / name
        with _open_parent(obj) as parent:
            s = os.stat(obj.name, dir_fd=parent, follow_symlinks=False)
            directory = stat.S_ISDIR(s.st_mode)
            size = 3 if directory and not trash else len(expected)
            _require(_signature(s)[:size] == expected[:size], "删除前身份变化")
            if trash:
                with _open_parent(trash) as dest:
                    rename = ctypes.CDLL(None, use_errno=True).renameatx_np
                    rename.argtypes = [
                        ctypes.c_int,
                        ctypes.c_char_p,
                        ctypes.c_int,
                        ctypes.c_char_p,
                        ctypes.c_uint,
                    ]
                    # Darwin 的 RENAME_EXCL 禁止覆盖。
                    if rename(
                        parent, os.fsencode(obj.name), dest, os.fsencode(trash.name), 4
                    ):
                        err = ctypes.get_errno()
                        raise OSError(err, os.strerror(err))
            elif directory:
                os.rmdir(obj.name, dir_fd=parent)
            else:
                os.unlink(obj.name, dir_fd=parent)


def _free(state):
    stats = os.statvfs(state)
    return stats.f_bavail * stats.f_frsize


def read_plan(state, plan_id):
    _require(re.fullmatch("[0-9a-f]{64}", plan_id), "计划编号无效")
    path = Path(state).absolute() / "plans" / plan_id
    with _open_parent(path) as parent:
        fd = os.open(
            plan_id, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent
        )
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        _require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_nlink == 1
            and not info.st_mode & 0o077
            and info.st_size < 48 * 1024 * 1024,
            "计划文件身份或大小异常",
        )
        raw = f.read(48 * 1024 * 1024)
    _require(plan_id == _digest(raw), "计划已被修改")
    return json.loads(raw)


def _journal(store, name, event=None):
    with _open_parent(store / name) as parent:
        flags = os.O_RDONLY if event is None else os.O_RDWR | os.O_CREAT | os.O_APPEND
        fd = os.open(name, flags | os.O_NONBLOCK | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    with os.fdopen(fd, "rb" if event is None else "r+b") as f:
        s = os.fstat(fd)
        _require(
            s.st_nlink == 1
            and s.st_uid == os.getuid()
            and stat.S_ISREG(s.st_mode)
            and not s.st_mode & 0o077,
            "日志异常",
        )
        if event is None:
            return [json.loads(line) for line in f]
        f.write(_bytes({"time": time.time(), **event}) + b"\n")
        f.flush()
        os.fsync(fd)


def execute(
    state,
    plan_id,
    items,
    *,
    dry_run=True,
    confirm=False,
    protected=(),
    rules_digest="",
    details=False,
    rules=(),
    archive_data=None,
):
    _require(re.fullmatch("[0-9a-f]{64}", plan_id), "计划编号无效")
    _require(dry_run or confirm is True, "缺少明确执行确认")
    guards = _guards(state, protected)
    with lock(state) as store:
        data = read_plan(state, plan_id)
        _require(data["created"] <= time.time() < data["expires"], "计划已失效")
        _require(
            data["rules_digest"] == rules_digest
            and data["rules"] == _digest(_bytes(rules)),
            "策略已变化",
        )
        selected = _select(data["items"], items)
        log = plan_id + ".jsonl"
        previous = _journal(store, log) if os.path.lexists(store / log) else []
        done = {r["id"] for r in previous if r["status"] == "completed"}
        interrupted = {r["id"] for r in previous if r["status"] == "executing"} - done
        results = []
        start = _free(state)
        for item in selected:
            key, path = item["id"], Path(item["path"])
            result = _summary(item, details)
            results.append(result)
            before = _free(state)
            started = False
            try:
                _require(key not in done, "已完成，不重复执行")
                _require(time.time() < data["expires"], "计划已过期")
                _require(
                    not data["target_free"] or before < data["target_free"],
                    "已达到可用空间目标",
                )
                _require(
                    not data["target_release"]
                    or before - start < data["target_release"],
                    "已达到释放目标",
                )
                _require(
                    _snapshot(path, guards, rules)[0] == item["inventory"],
                    "目录内容或身份变化",
                )
                _require(
                    path.stat().st_dev == store.stat().st_dev
                    or not (data["target_free"] or data["target_release"]),
                    "目标空间必须与状态库同卷",
                )
                if item["keep"]:
                    copy = Path(item["keep"][0])
                    _require(
                        _same(path, copy, guards) == item["keep"], "保留副本发生变化"
                    )
                trash = None
                if item["action"] == "trash":
                    trash = (
                        Path.home()
                        / ".Trash"
                        / (plan_id[:12] + "-" + key + "-" + path.name)
                    )
                    _require(
                        sys.platform == "darwin"
                        and trash.parent.resolve() == trash.parent
                        and trash.parent.stat().st_dev == path.stat().st_dev
                        and not trash.exists(),
                        "无法在同卷安全移入废纸篓",
                    )
                    result["destination"] = str(trash)
                if item.get("archive_id"):
                    from .archive import check_copy

                    check_copy(archive_data, item["archive_id"], path, guards)
                _check_busy(item["inventory"])
                if dry_run:
                    result["status"] = "verified"
                    continue
                for stage in ("authorized", "executing"):
                    _journal(
                        store, log, {**result, "status": stage, "before_bytes": before}
                    )
                started = True
                _require(
                    _snapshot(path, guards, rules)[0] == item["inventory"],
                    "执行前身份变化",
                )
                if item["keep"]:
                    _require(
                        _same(path, copy, guards) == item["keep"], "执行前保留副本变化"
                    )
                _apply(path, item, trash)
                result["status"] = "completed"
            except (
                OSError,
                ValueError,
                RecursionError,
                subprocess.SubprocessError,
            ) as error:
                result.update(
                    status="failed" if started else "skipped", reason=str(error)
                )
                if key in interrupted:
                    result["check_interruption"] = True
            if not dry_run:
                result.update(before_bytes=before, after_bytes=_free(state))
                _journal(store, log, result)
        after = _free(state)
        return dict(
            status="dry_run"
            if dry_run
            else (
                "completed"
                if results and all(r["status"] == "completed" for r in results)
                else "partial"
            ),
            plan_id=plan_id,
            results=results,
            before_bytes=start,
            after_bytes=after,
            released_bytes=0 if dry_run else after - start,
        )
