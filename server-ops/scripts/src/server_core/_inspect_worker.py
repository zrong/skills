"""由受信适配器通过 SSH 发送的 Linux 只读工作程序，兼容远端 Python 3.8+。"""

import hashlib
import json
import os
import stat
import subprocess
import shutil
from decimal import Decimal, InvalidOperation
import sys
from contextlib import contextmanager


def parts(name):
    segments = name.split("/")
    if (
        any(seg in ("", ".", "..") for seg in segments)
        or "\\" in name
        or "\x00" in name
    ):
        raise ValueError("路径无效")
    return segments


def mount_id(fd):
    with open("/proc/self/fdinfo/%d" % fd, encoding="ascii") as f:
        for line in f:
            if line.startswith("mnt_id:"):
                return int(line.split()[1])
    raise ValueError("无法验证挂载")


@contextmanager
def opened(start, segments, directory, mount=None):
    fd = os.dup(start)
    try:
        for i, component in enumerate(segments):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if directory or i < len(segments) - 1:
                flags |= os.O_DIRECTORY
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            if mount is not None and mount_id(fd) != mount:
                raise ValueError("跨挂载访问")
        yield fd
    finally:
        os.close(fd)


def identity(fd):
    meta = os.fstat(fd)
    if not stat.S_ISREG(meta.st_mode):
        raise ValueError("需要普通文件")
    return meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns


def media_duration(fd):
    # 固定使用打开的文件描述符，避免路径被替换。媒体不能触发外部网络请求。
    binary = shutil.which("ffprobe") or os.path.expanduser("~/.local/bin/ffprobe")
    value = (
        subprocess.check_output(
            [
                binary,
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-f",
                "mov",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                "/proc/self/fd/%d" % fd,
            ],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(fd,),
            timeout=30,
        )
        .decode("ascii")
        .strip()
    )
    seconds = Decimal(value)
    if not seconds.is_finite() or seconds <= 0:
        raise ValueError("媒体时长无效")
    return value


def inspect_file(root, name, mount, duration=False):
    components = parts(name)
    with opened(root, components, False, mount) as fd:
        before = identity(fd)
        digest = hashlib.sha256()
        count = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            count += len(chunk)
            digest.update(chunk)
        extra = {"duration_seconds": media_duration(fd)} if duration else {}
        with opened(root, components, False, mount) as current:
            if (
                before != identity(fd)
                or before != identity(current)
                or count != before[2]
            ):
                return {"status": "changed"}
        return {
            "status": "ok",
            "size_bytes": count,
            "sha256": digest.hexdigest(),
            **extra,
        }


def inspect_batch(request):
    root, mount = request["root"], request["mount"]
    base = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        prefix = parts(mount[1:])
        segments = parts(root[1:])
        if (
            not root.startswith("/")
            or not mount.startswith("/")
            or segments[: len(prefix)] != prefix
        ):
            raise ValueError("根目录超出挂载")
        with opened(base, prefix, True) as volume:
            mid = mount_id(volume)
            with opened(base, prefix[:-1], True) as parent:
                if mid == mount_id(parent):
                    raise ValueError("指定位置未挂载")
            with opened(volume, segments[len(prefix) :], True, mid) as folder:
                stats = os.fstatvfs(folder)
                items = []
                for name in request["paths"]:
                    try:
                        result = inspect_file(
                            folder, name, mid, request.get("duration", False)
                        )
                    except (
                        OSError,
                        ValueError,
                        InvalidOperation,
                        subprocess.SubprocessError,
                    ) as exc:
                        result = {"status": "error", "error": type(exc).__name__}
                    items.append(dict(result, path=name))
                return {"items": items, "free_bytes": stats.f_bavail * stats.f_frsize}
    finally:
        os.close(base)


if __name__ == "__main__":
    print(json.dumps(inspect_batch(json.load(sys.stdin))))
