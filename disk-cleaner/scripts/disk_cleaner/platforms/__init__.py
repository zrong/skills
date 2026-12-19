"""文件系统身份和只读空间探测。"""

import hashlib
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path


def _command(*args):
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=1)
    except (subprocess.SubprocessError, OSError):
        return b""


def _fingerprint(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:32]


def disk(root):
    root = Path(root).resolve(strict=True)
    stat = root.stat()
    total, _, free = shutil.disk_usage(root)
    machine = device = None
    source = "statvfs"
    if sys.platform == "darwin":
        match = re.search(
            rb'"IOPlatformUUID" = "([^"]+)"',
            _command("/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"),
        )
        machine = match.group(1) if match else None
        # 查询挂载点，避免 diskutil 不接受普通子目录。
        mount = root
        while mount.parent != mount and mount.parent.stat().st_dev == stat.st_dev:
            mount = mount.parent
        data = Path("/System/Volumes/Data")
        if stat.st_dev == data.stat().st_dev:
            mount = data
        raw = _command("/usr/sbin/diskutil", "info", "-plist", str(mount))
        info = plistlib.loads(raw) if raw else {}
        device = info.get("VolumeUUID") or info.get("DiskUUID")
        if info.get("APFSContainerSize") and "APFSContainerFree" in info:
            total, free = info["APFSContainerSize"], info["APFSContainerFree"]
            source = "APFSContainerFree"
    elif sys.platform.startswith("linux"):
        try:
            machine = Path("/etc/machine-id").read_text().strip()
        except OSError:
            pass
        device = _command("/usr/bin/findmnt", "-nro", "UUID", "-T", str(root)).strip()
    return dict(
        available_bytes=free,
        capacity_bytes=total,
        source=source,
        machine_id=_fingerprint(machine or platform.node()),
        disk_id=_fingerprint(
            device
            or (
                stat.st_dev,
                getattr(os.statvfs(root), "f_fsid", 0) if hasattr(os, "statvfs") else 0,
            )
        ),
        stable_identity=bool(machine and device),
    )


def mounts():
    result = set()
    if sys.platform == "darwin":
        for line in os.fsdecode(_command("/sbin/mount")).splitlines():
            if " on " in line:
                result.add(line.partition(" on ")[2].rsplit(" (", 1)[0])
    elif sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/self/mountinfo").read_text().splitlines():
                result.add(line.split()[4].replace(r"\040", " "))
        except OSError:
            pass
    return result
