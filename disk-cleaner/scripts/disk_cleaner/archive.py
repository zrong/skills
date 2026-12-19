"""归档只创建副本，清理授权由独立计划管理。"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
import unicodedata
from contextlib import closing


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _encode(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=True).encode()


def _path(path):
    path = Path(path).expanduser().absolute()
    if path.resolve() != path or path.is_symlink() or not path.name:
        raise ValueError("拒绝根目录、越界路径或软链入口")
    return path


def _norm(name):
    return unicodedata.normalize("NFKC", str(name)).casefold().rstrip(" .")


def _safe_name(name):
    from .safety import _check_name

    n = _norm(name)
    if (
        not n
        or n
        in {
            ".config",
            ".local",
            ".claude",
            "agent_config.toml",
            ".envrc",
            "authorized_keys",
            "credentials.json",
            "secrets.json",
            ".git-credentials",
            "launchdaemons",
            ".bashrc",
            ".profile",
            ".bash_profile",
            ".zprofile",
            ".zshenv",
            ".zshrc",
            "id_ecdsa",
            "id_dsa",
        }
        or n.startswith((".env.", "id_ed25519", "id_rsa", "id_ecdsa"))
        or n.endswith((".p8", ".ppk", ".keystore"))
    ):
        raise ValueError("存在敏感文件或启动入口")
    _check_name(n)


def _boundary(path, protected):
    home = Path.home().resolve()
    base = home if home in path.parents else Path("/Volumes")
    if base not in path.parents or path.parent == Path("/Volumes"):
        raise ValueError("仅支持用户目录或已挂载数据卷内的明确路径")
    for part in path.relative_to(base).parts:
        # 安装目录由显式保护列表拦截，允许工作目录名与工具同名。
        if _norm(part) != "disk-cleaner":
            _safe_name(part)
    folded = Path(*(_norm(part) for part in path.parts))
    for item in protected:
        blocked = Path(
            *(_norm(part) for part in Path(item).expanduser().absolute().parts)
        )
        if folded.is_relative_to(blocked) or blocked.is_relative_to(folded):
            raise ValueError("归档或恢复命中保护路径")


def _device(parent):
    mount = parent
    while not mount.is_mount():
        if mount.parent == mount:
            raise ValueError("无法确定挂载点")
        mount = mount.parent
    if str(parent).startswith("/Volumes/") and mount == Path("/"):
        raise ValueError("目标卷未挂载")
    if sys.platform == "darwin":
        raw = subprocess.run(
            ["/usr/sbin/diskutil", "info", "-plist", str(mount)],
            capture_output=True,
            timeout=10,
        )
        uid = (
            plistlib.loads(raw.stdout).get("VolumeUUID") if not raw.returncode else None
        )
        if not uid:
            raise ValueError("目标卷身份无法核实")
    else:
        uid = str(mount.stat().st_dev)
    return _digest(uid.encode())


def _hash(path):
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _entry(path, level, full=True):
    st = path.lstat()
    if st.st_uid != os.getuid() or st.st_mode & (stat.S_ISUID | stat.S_ISGID):
        raise ValueError("归档对象归属或权限不安全")
    if stat.S_ISDIR(st.st_mode):
        item = {"type": "dir"}
    elif stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
        item = {"type": "file", "size": st.st_size}
        if full:
            item["sha256"] = _hash(path)
    elif stat.S_ISLNK(st.st_mode) and level == "L3":
        item = {"type": "link", "target": os.readlink(path)}
    else:
        raise ValueError("不支持特殊文件、硬链接或低等级软链归档")
    if level != "L1":
        item.update(mode=stat.S_IMODE(st.st_mode), mtime_ns=st.st_mtime_ns)
    if level == "L3":
        attrs = _digest(
            subprocess.check_output(["/usr/bin/xattr", "-slx", str(path)], timeout=30)
        )
        acl = subprocess.check_output(["/bin/ls", "-ldeb", str(path)], timeout=10)
        item.update(
            attrs=attrs,
            acl=_digest(b"\n".join(acl.splitlines()[1:])),
            uid=st.st_uid,
            gid=st.st_gid,
        )
    return item


def _rules(path, rules):
    # 与清理共享路径匹配，针对尚未创建的目标也拒绝穿过保护区域。
    from .safety import _fold
    from fnmatch import fnmatchcase

    for rule in rules:
        if rule.get("action") in ("ignore", "protect") or rule.get("protect_accepted"):
            pattern = _fold(os.path.expanduser(rule["pattern"]))
            if any(fnmatchcase(_fold(part), pattern) for part in [path, *path.parents]):
                raise ValueError("命中个人归档保护规则")


def _tree(root, level, full=True, rules=()):
    if level not in ("L1", "L2", "L3") or (level == "L3" and sys.platform != "darwin"):
        raise ValueError("请选择 L1、L2 或 macOS L3，L4 需人工验收")
    if root.is_symlink():
        raise ValueError("根对象不能为链接")
    dev = root.stat().st_dev
    result = {}
    stack = [root]
    while stack:
        path = stack.pop()
        _rules(path, rules)
        _safe_name(path.name)
        if path.lstat().st_dev != dev:
            raise ValueError("不跨越挂载点")
        item = _entry(path, level, full)
        if item["type"] == "dir":
            stack.extend(path.iterdir())
        if item["type"] == "link" and (
            os.path.isabs(item["target"])
            or not path.resolve(strict=True).is_relative_to(root)
        ):
            raise ValueError("软链必须指向归档内的对象")
        result[str(path.relative_to(root))] = item
    return result


def _publish(src, dst):
    """拒绝覆盖检查后出现的目标，系统缺少独占改名能力时直接失败。"""
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rc = libc.renamex_np(os.fsencode(src), os.fsencode(dst), 4)
    elif hasattr(libc, "renameat2"):
        rc = libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1)
    else:
        raise ValueError("系统缺少独占改名能力")
    if rc:
        raise OSError(ctypes.get_errno(), "发布失败，没有覆盖目标")


def _copy(src, dst, records, level):
    """暂存树只增不改，重试复核已完成的文件。"""
    dirs = []
    for name, expected in sorted(records.items()):
        if (
            Path(name).is_absolute()
            or ".." in Path(name).parts
            or str(Path(name)) != name
        ):
            raise ValueError("恢复清单包含非法相对路径")
        for part in Path(name).parts:
            _safe_name(part)
        target, original = dst / name, src / name
        if (
            original.parent.resolve() != original.parent
            or _entry(original, level) != expected
        ):
            raise ValueError("源对象与预检结果不一致")
        if target.parent.resolve() != target.parent or target.is_symlink():
            raise ValueError("暂存路径出现软链")
        if expected["type"] == "dir":
            target.mkdir(mode=0o700, exist_ok=True)
            dirs.append((original, target))
        elif target.exists():
            if _entry(target, level) != expected:
                raise ValueError("暂存对象不匹配，请检查后改用新的目标")
        else:
            import tempfile

            with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
                tmp = Path(scratch) / "copy"
                if level == "L3":
                    subprocess.run(
                        [
                            "/usr/bin/ditto",
                            "--rsrc",
                            "--extattr",
                            "--acl",
                            str(original),
                            str(tmp),
                        ],
                        check=True,
                        capture_output=True,
                    )
                else:
                    shutil.copy2(original, tmp, follow_symlinks=False)
                if _entry(tmp, level) != expected:
                    raise ValueError("复制后的内容或属性不一致")
                _publish(tmp, target)
    for original, target in reversed(dirs):
        if level == "L3":
            # macOS copyfile.h 的 COPYFILE_METADATA 与 COPYFILE_NOFOLLOW。
            copy = ctypes.CDLL(None, use_errno=True).copyfile
            if copy(os.fsencode(original), os.fsencode(target), None, 7 | (3 << 18)):
                raise OSError(ctypes.get_errno(), "复制目录元数据失败")
        else:
            shutil.copystat(original, target, follow_symlinks=False)
    if _tree(dst, level) != records or _tree(src, level) != records:
        raise ValueError("源或副本发生变化，未发布")


def _db(data):
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    dbfile = _path(data / "archives.sqlite3")
    dbfile.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(dbfile, isolation_level=None)
    db.execute(
        "CREATE TABLE IF NOT EXISTS bundles(id TEXT PRIMARY KEY, body TEXT, verified REAL)"
    )
    return db


def _inspect(body, full, protected=(), rules=()):
    dest = _path(body["dest"])
    _boundary(dest, protected)
    _rules(dest, rules)
    if _device(dest.parent) != body["disk_id"]:
        raise ValueError("归档卷身份不符")
    manifest = _path(dest / "manifest.json")
    if (
        not manifest.is_file()
        or manifest.stat().st_nlink != 1
        or manifest.stat().st_size != len(_encode(body))
        or manifest.read_bytes() != _encode(body)
    ):
        raise ValueError("归档清单改变")
    records = body["records"]
    if not full:
        records = {
            n: {k: v for k, v in row.items() if k != "sha256"}
            for n, row in records.items()
        }
    if _tree(dest / "payload", body["level"], full, rules) != records:
        raise ValueError("归档内容不匹配")


def _load(data, archive_id):
    with closing(_db(data)) as db:
        row = db.execute(
            "SELECT body FROM bundles WHERE id=?", (archive_id,)
        ).fetchone()
    if not row or _digest(row[0].encode()) != archive_id:
        raise ValueError("未知归档或索引损坏")
    return json.loads(row[0])


def verify(data, archive_id="all", *, since_days=None, full=True, **options):
    with closing(_db(data)) as db:
        rows = db.execute("SELECT id,verified FROM bundles").fetchall()
        reports = []
        for aid, last in rows:
            if archive_id not in ("all", aid):
                continue
            if (
                since_days is not None
                and last
                and time.time() - last < since_days * 86400
            ):
                continue
            report = {"archive_id": aid, "last_verified": last}
            try:
                body = _load(data, aid)
                report.update(
                    source=body["source"], dest=body["dest"], level=body["level"]
                )
                _inspect(
                    body, full, options.get("protected", ()), options.get("rules", ())
                )
                if full:
                    report["last_verified"] = time.time()
                    db.execute(
                        "UPDATE bundles SET verified=? WHERE id=?",
                        (report["last_verified"], aid),
                    )
                report["status"] = "verified" if full else "metadata_only"
            except (ValueError, OSError, subprocess.SubprocessError) as e:
                report.update(status="failed", error=str(e))
            reports.append(report)
        if archive_id != "all" and not any(r[0] == archive_id for r in rows):
            raise ValueError("未知归档")
        return {
            "status": "failed"
            if any(r["status"] == "failed" for r in reports)
            else "ok",
            "archives": reports,
        }


def _preflight(src, dest, records, disk_id, confirm):
    if not dest.parent.is_dir() or dest.is_relative_to(src) or src.is_relative_to(dest):
        raise ValueError("目标父目录须存在且源与目标不能重叠")
    actual = _device(dest.parent)
    if disk_id and disk_id != actual:
        raise ValueError("预检磁盘身份与当前不符")
    if (
        confirm
        and not disk_id
        and (
            dest.parent.stat().st_dev != Path.home().stat().st_dev
            or str(dest).startswith("/Volumes/")
        )
    ):
        raise ValueError("请先预检并指定目标磁盘标识")
    size = sum(item.get("size", 0) for item in records.values())
    free = shutil.disk_usage(dest.parent).free
    return {
        "disk_id": actual,
        "required_bytes": size,
        "free_bytes": free,
        "count": len(records),
        "status": "dry_run",
    }


def archive(
    data,
    source,
    dest,
    *,
    confirm=False,
    level="L2",
    disk_id=None,
    state=None,
    protected=(),
    **options,
):
    from .safety import lock

    src, dest = _path(source), _path(dest)
    guards = [data, state or data, *protected]
    _boundary(src, guards)
    _boundary(dest, guards)
    if data.resolve().is_relative_to(src) or dest.is_relative_to(data.resolve()):
        raise ValueError("归档路径不能与索引重叠")
    rules = options.get("rules", ())
    _rules(dest, rules)
    records = _tree(src, level, rules=rules)
    for rel in records:
        _rules(dest / "payload" / rel, rules)
    result = _preflight(src, dest, records, disk_id, confirm)
    body = dict(
        source=str(src),
        dest=str(dest),
        disk_id=result["disk_id"],
        level=level,
        records=records,
    )
    raw = _encode(body)
    aid = result["archive_id"] = _digest(raw)
    if not confirm:
        return result
    with lock(state or data), closing(_db(data)) as db:
        db.execute(
            "INSERT OR IGNORE INTO bundles VALUES(?,?,NULL)", (aid, raw.decode())
        )
        if not dest.exists():
            stage = _path(dest.parent / (".disk-cleaner-" + aid))
            stage.mkdir(mode=0o700, exist_ok=True)
            if stage.stat().st_uid != os.getuid() or stage.stat().st_mode & 0o077:
                raise ValueError("目标不支持私有暂存目录")
            if any(p.name not in ("manifest.json", "payload") for p in stage.iterdir()):
                raise ValueError("暂存区存在其他对象")
            manifest = _path(stage / "manifest.json")
            if not manifest.exists():
                with manifest.open("xb") as out:
                    out.write(raw)
            if (
                not manifest.is_file()
                or manifest.stat().st_nlink != 1
                or manifest.stat().st_size != len(raw)
                or manifest.read_bytes() != raw
            ):
                raise ValueError("临时清单不一致")
            payload = stage / "payload"
            done = _tree(payload, level) if payload.exists() else {}
            needed = sum(
                v.get("size", 0) for n, v in records.items() if done.get(n) != v
            )
            if needed > shutil.disk_usage(stage).free:
                raise ValueError("目标空间不足")
            _copy(src, payload, records, level)
            if _path(stage) != stage or _device(stage.parent) != result["disk_id"]:
                raise ValueError("目标卷已变化")
            _publish(stage, dest)
        _inspect(body, True)
        if _tree(src, level) != records:
            raise ValueError("最终复核时源已改变")
        db.execute("UPDATE bundles SET verified=? WHERE id=?", (time.time(), aid))
        return {
            **result,
            "status": "verified",
            "source_removed": False,
            "dest": str(dest),
        }


def restore(
    data,
    archive_id,
    dest,
    *,
    confirm=False,
    disk_id=None,
    state=None,
    protected=(),
    **options,
):
    from .safety import lock

    dest = _path(dest)
    guards = [data, state or data, *protected]
    _boundary(dest, guards)
    body = _load(data, archive_id)
    rules = options.get("rules", ())
    _inspect(body, True, guards, rules)
    for rel in body["records"]:
        _rules(dest / rel, rules)
    src = Path(body["dest"]) / "payload"
    result = _preflight(src.parent, dest, body["records"], disk_id, confirm)
    if dest.exists() or dest.is_relative_to(data.resolve()):
        raise ValueError("恢复目标必须是新的路径，且不能位于索引目录")
    if not confirm:
        return result
    with lock(state or data):
        wrapper = _path(
            dest.parent / (".restore-" + _digest(_encode([archive_id, str(dest)])))
        )
        wrapper.mkdir(mode=0o700, exist_ok=True)
        if wrapper.stat().st_uid != os.getuid() or wrapper.stat().st_mode & 0o077:
            raise ValueError("恢复暂存区不安全")
        stage = _path(wrapper / "payload")
        if result["required_bytes"] > result["free_bytes"] and not stage.exists():
            raise ValueError("恢复空间不足")
        _copy(src, stage, body["records"], body["level"])
        if _device(dest.parent) != result["disk_id"]:
            raise ValueError("目标卷已变化")
        _publish(stage, dest)
        wrapper.rmdir()
        return {**result, "status": "restored", "dest": str(dest)}


def check_copy(data, archive_id, source, protected=()):
    """复核源和完整归档，单独授权的清理计划才可使用此证明。"""
    if not data or not archive_id:
        raise ValueError("缺少归档索引")
    body = _load(data, archive_id)
    if body["source"] != str(source) or body["level"] not in ("L1", "L2", "L3"):
        raise ValueError("原件路径或归档等级不匹配")
    _inspect(body, True, protected)
    if _tree(source, body["level"]) != body["records"]:
        raise ValueError("原件自归档后已变更")
