"""macOS 只读进程盘点，停止预览与文件清理分别授权。"""

import hashlib
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def _run(*argv, empty=False):
    proc = subprocess.run(
        argv,
        capture_output=True,
        timeout=15,
        env={
            "PATH": "/usr/bin:/bin:/usr/sbin",
            "LC_ALL": "C",
            "HOME": str(Path.home()),
        },
    )
    if proc.returncode and not (empty and proc.returncode == 1 and not proc.stderr):
        raise ValueError(f"{Path(argv[0]).name} 无法确认进程状态")
    return proc.stdout.decode(errors="replace")


def _lsof(*flags):
    return _run(
        "/usr/sbin/lsof", "-w", "-nP", "-a", "-u", str(os.getuid()), *flags, empty=True
    )


def _labels():
    result = {}
    for line in _run("/bin/launchctl", "list").splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit():
            result[int(parts[0])] = parts[2]
    return result


def _listeners():
    rows = {}
    pid = None
    for line in _lsof("-iTCP", "-sTCP:LISTEN", "-Fpcn").splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        if pid and line.startswith("n"):
            rows.setdefault(pid, set()).add(line[1:])
    return rows


def _deleted():
    # 按设备号与 inode 去重。同一文件可同时被多个进程引用。
    rows = {}
    pid = None
    record = {}
    for line in _lsof("+L1", "-FpcDifs").splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("f"):
            record = {}
        elif line[:1] in ("D", "i", "s"):
            record[line[0]] = line[1:]
            if len(record) == 3 and pid and record["s"].isdigit():
                key = (record["D"], record["i"])
                entry = rows.setdefault(
                    key, {"logical_bytes": int(record["s"]), "pids": []}
                )
                if pid not in entry["pids"]:
                    entry["pids"].append(pid)
    return list(rows.values())


def _identity(pid):
    row = _run(
        "/bin/ps", "-ww", "-p", str(pid), "-o", "uid=,ppid=,lstart=,comm="
    ).split(None, 7)
    if len(row) != 8 or int(row[0]) != os.getuid():
        raise ValueError("进程已退出或不属于当前用户")
    executable = Path(row[7].strip()).name.lower()
    command = _run("/bin/ps", "-ww", "-p", str(pid), "-o", "command=")
    kind = "other"
    if re.fullmatch(r"python(?:[0-9.]+)?", executable):
        kind = "python"
        if re.search(r"(?:^|\s)\S*[/]spine\.py\s+serve\s", command):
            kind = "spine"
        elif re.search(r"\s-m\s+http\.server(?:\s|$)", command):
            kind = "http.server"
    elif executable == "node":
        kind = (
            "vite"
            if re.search(
                r"/(?:node_modules/\.bin/vite|vite/bin/vite\.js)(?:\s|$)", command
            )
            else "node"
        )
    digest = hashlib.sha256(repr((pid, row, command)).encode()).hexdigest()
    return {
        "pid": pid,
        "name": executable,
        "kind": kind,
        "ppid": int(row[1]),
        "start": " ".join(row[2:7]),
        "fingerprint": digest,
    }


def audit():
    if sys.platform != "darwin":
        raise ValueError("进程审计目前仅支持 macOS")
    issues = []
    try:
        labels = _labels()
    except (ValueError, OSError, subprocess.TimeoutExpired):
        labels = None
        issues.append("未能确认 launchd 托管状态，禁用停止操作")
    services = []
    for pid, addresses in _listeners().items():
        try:
            entry = _identity(pid)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            issues.append(f"进程 {pid} 已退出或不可见")
            continue
        entry["listeners"] = sorted(addresses)
        entry["launchd"] = (labels or {}).get(pid)
        entry["stoppable"] = (
            labels is not None
            and pid not in labels
            and entry["ppid"] > 1
            and pid not in (os.getpid(), os.getppid())
            and entry["kind"] in ("spine", "http.server", "vite")
            and all(a.startswith(("127.0.0.1:", "[::1]:")) for a in addresses)
        )
        services.append(entry)
    return {
        "status": "partial" if issues else "ok",
        "services": services,
        "deleted_open": _deleted(),
        "issues": issues,
    }


def stop(pid, fingerprint, confirm=False):
    if pid <= 1 or os.geteuid() == 0:
        raise ValueError("需要明确确认指定的用户预览进程")
    row = next((s for s in audit()["services"] if s["pid"] == pid), None)
    if not row or not row["stoppable"] or row["fingerprint"] != fingerprint:
        raise ValueError("进程已变化、受监督或不属于明确支持的本机预览")
    if confirm is not True:
        return {"status": "dry_run", "service": row}
    if pid in _labels() or _identity(pid)["fingerprint"] != fingerprint:
        raise ValueError("进程身份或托管状态改变")
    os.kill(pid, signal.SIGTERM)
    for _ in range(10):
        time.sleep(0.2)
        if pid not in _listeners():
            break
    remaining = _listeners()
    active = any(set(row["listeners"]) & addresses for addresses in remaining.values())
    return {
        "pid": pid,
        "status": "still_listening" if active else "listeners_closed",
        "verified": not active,
    }
