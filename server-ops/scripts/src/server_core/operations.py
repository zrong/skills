"""只读采样和有边界的写入操作。"""

import json
import socket
from .inventory import SAFE, require, path
from . import caddy

WINDOWS = {
    "monitor": "Get-CimInstance Win32_OperatingSystem | Select-Object FreePhysicalMemory,TotalVisibleMemorySize,LastBootUpTime",
    "status": "Get-CimInstance Win32_OperatingSystem | Select-Object Caption,LastBootUpTime,FreePhysicalMemory",
    "storage": "Get-PSDrive -PSProvider FileSystem | Select-Object Name,Free,Used",
    "services": "Get-Service | Where-Object Status -eq Running | Select-Object Name",
    "network": "Get-NetTCPConnection -State Listen | Select-Object -ExpandProperty LocalPort -Unique",
    "ssh-check": "[Environment]::MachineName",
}
COMMANDS = {
    "status": "uname -srm; uptime; df -Pk / | tail -1",
    "ssh-check": "hostname; id -un",
    "storage": "df -Pk -l | awk 'NR==1 || $1 ~ /^\\/dev\\// {print $2,$3,$4,$5,$6}'; if command -v lsblk >/dev/null; then lsblk -no NAME,TYPE,SIZE,FSTYPE,MOUNTPOINT; fi",
    "network": "if command -v ss >/dev/null; then ss -Hlntu | awk '{print $1,$5}'; else netstat -an | grep LISTEN | head -60; fi",
    "docker": "docker version --format '{{.Server.Version}}'; docker info --format '{{.DockerRootDir}}'; docker ps -a --format '{{.Names}} {{.Status}}'; docker compose ls --format table | awk '{print $1,$2}'",
    "images": "docker image ls --format '{{.Repository}}:{{.Tag}} {{.ID}} {{.Size}}'",
    "services": "if command -v systemctl >/dev/null; then systemctl --failed --no-pager --no-legend | awk '{print $1,$2,$3}'; fi; if command -v docker >/dev/null; then docker ps --format '{{.Names}} {{.Status}}'; fi",
    "monitor": "uptime; df -Pk / | tail -1; if test -r /proc/meminfo; then grep -E '^Mem(Total|Available)' /proc/meminfo; fi",
    "bootstrap-check": """test -r /etc/os-release; . /etc/os-release; echo "$ID $VERSION_ID"
case "$ID" in debian|ubuntu) ;; *) exit 2;; esac
for bin in docker containerd tailscale caddy logrotate sudo timedatectl; do command -v "$bin" || echo "$bin missing"; done
timedatectl show -p NTP -p NTPSynchronized || :
findmnt -n -o TARGET,FSTYPE /; lsblk -no NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT
if command -v ufw >/dev/null; then sudo -n ufw status || echo firewall-unknown; fi
ss -Hlntu | awk '{print $1,$5}'""",
}


def tailscale(server, op="status", peer=None, apply=False):
    prefix = (
        ["docker", "exec", server.host["tailscale_container"]]
        if "tailscale_container" in server.host
        else []
    )
    command = prefix + ["tailscale"]
    if op in ("status", "peers", "dns", "routes"):
        data = json.loads(server.run(command + ["status", "--json"]))
        result = dict(
            state=data.get("BackendState"),
            online=data.get("Self", {}).get("Online"),
            peers=len(data.get("Peer") or {}),
        )
        result["ok"] = result["state"] == "Running" and result["online"] is not False
        if op == "peers":
            result["nodes"] = [
                dict(
                    name=p.get("HostName"),
                    online=p.get("Online"),
                    relay=p.get("Relay"),
                    platform=p.get("OS"),
                    last_seen=p.get("LastSeen"),
                )
                for p in (data.get("Peer") or {}).values()
            ]
        if op == "dns":
            result.update(
                suffix=data.get("MagicDNSSuffix"),
                dns=data.get("CurrentTailnet", {}).get("MagicDNSEnabled"),
            )
        if op == "routes":
            result["routes"] = {
                p.get("HostName"): p["PrimaryRoutes"]
                for p in (data.get("Peer") or {}).values()
                if p.get("PrimaryRoutes")
            }
        return result
    if op == "ping":
        require(peer and SAFE.fullmatch(peer), "需要节点名")
        return {
            "reachable": bool(
                server.run(command + ["ping", "--c", "2", peer], timeout=25)
            )
        }
    if op == "netcheck":
        return {
            "diagnostics": [
                s.strip()
                for s in server.run(command + ["netcheck"]).decode().splitlines()
                if any(
                    k in s
                    for k in ("UDP:", "MappingVaries", "Nearest DERP", "PortMapping")
                )
            ]
        }
    choices = {
        "up": ["up", "--timeout=15s"],
        "accept-routes": ["set", "--accept-routes=true"],
        "reject-routes": ["set", "--accept-routes=false"],
        "accept-dns": ["set", "--accept-dns=true"],
        "reject-dns": ["set", "--accept-dns=false"],
    }
    require(op in choices, "未知网络操作")
    args = command + choices[op]
    if not apply:
        return {"plan": args}
    server.run(args, timeout=25)
    return tailscale(server)


def windows_json(server, expression):
    require(server.host["platform"] == "windows", "需要 Windows 主机")
    return json.loads(
        server.script("@(" + expression + ") | ConvertTo-Json -Depth 4 -Compress")
        or b"[]"
    )


def observe(server, action, *, days=None, public=True, peer=None):
    platform = server.host["platform"]
    if action.startswith("tailscale"):
        return tailscale(server, action.partition("-")[2] or "status", peer)
    if platform == "windows":
        require(action in WINDOWS, "Windows 不支持此操作")
        return {"result": windows_json(server, WINDOWS[action])}
    if action in ("caddy", "issuers", "certs"):
        return caddy.inspect(server, action, days, public)
    if action == "layout":
        existing = (
            server.script(
                "\n".join(
                    f"if test -d {v}; then echo {k}; fi"
                    for k, v in server.paths.items()
                )
            )
            .decode()
            .splitlines()
        )
        return {
            k: {"path": v, "exists": k in existing} for k, v in server.paths.items()
        }
    if action == "check":
        code = COMMANDS["status"]
        for m in server.host.get("mounts", []):
            code += "\nmountpoint -q " + path(m)
        for s in server.host.get("services", []):
            code += "\nsystemctl is-active " + s
        return {"health": server.script(code).decode().splitlines(), "ok": True}
    require(action in COMMANDS, "不支持该操作")
    return {"result": server.script(COMMANDS[action]).decode().splitlines()}


def logs(server, unit, lines=100):
    require(SAFE.fullmatch(unit) and 1 <= lines <= 1000, "日志参数无效")
    # 不回传 MESSAGE
    return (
        server.run(
            [
                "journalctl",
                "--no-pager",
                "-u",
                unit,
                "-n",
                str(lines),
                "-o",
                "json",
                "--output-fields=PRIORITY,_SYSTEMD_UNIT",
            ]
        )
        .decode()
        .splitlines()
    )


def service(server, name, action="status", *, apply=False, compose=None):
    require(
        SAFE.fullmatch(name)
        and action in {"status", "start", "stop", "restart", "reload"},
        "服务操作无效",
    )
    if compose:
        require(action != "reload", "Compose 不支持通用 reload")
        cmd = (
            "cd "
            + path(compose)
            + " && docker compose "
            + {"status": "ps", "start": "up -d", "stop": "stop", "restart": "restart"}[
                action
            ]
            + " "
            + name
        )
    else:
        cmd = (
            "systemctl " + ("is-active" if action == "status" else action) + " " + name
        )
    if action != "status" and not apply:
        return {"plan": cmd}
    server.run(cmd)
    return {"ok": True}


def tcp(host, port):
    with socket.create_connection((host, port), timeout=6):
        return {"reachable": True}


def backup(server, remote, expected):
    return {"ok": server.sha256(remote) == expected}
