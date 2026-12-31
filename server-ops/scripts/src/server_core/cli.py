import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from . import Inventory, Server, require
from .operations import observe, tailscale, service, logs, tcp, backup
from .bootstrap import bootstrap
from .tls import http_status, probe
from .caddy import reload


def execute(s, a):
    op = a.command
    write = op in {
        "bootstrap",
        "caddy-reload",
        "service",
        "upload",
        "download",
        "sync",
        "tailscale-config",
    }
    if a.apply:
        fields = [s.name, op, a.item]
        if op in ("upload", "download", "sync"):
            require(a.remote, "需要远端路径")
            fields.append(a.remote)
        if op == "service":
            fields.extend([a.action] + ([a.compose] if a.compose else []))
        if op == "bootstrap" and a.item == "account":
            fields.append(a.user)
        require(
            write and a.confirm == "/".join(fields), "请核对主机、操作和参数后单独确认"
        )
    if op == "info":
        return dict(
            name=s.name,
            platform=s.host["platform"],
            paths=s.paths,
            purposes=list(s.host["connections"]),
            group=s.host.get("group"),
        )
    if op == "bootstrap":
        return bootstrap(s, a.item or "check", a.apply, a.user, a.public_key)
    if op == "caddy-reload":
        return reload(s, a.item, apply=a.apply)
    if op == "service":
        return service(s, a.item, a.action, apply=a.apply, compose=a.compose)
    if op == "logs":
        return {"entries": logs(s, a.item)}
    if op == "upload":
        return s.upload(a.item, a.remote, apply=a.apply)
    if op == "download":
        return s.download(a.remote, a.item, apply=a.apply)
    if op == "sync":
        require(a.item and a.remote, "需要本地和远端路径")
        return {
            "changes": s.rsync(a.item, a.remote, apply=a.apply).decode().splitlines()
        }
    if op == "backup-check":
        return backup(s, a.remote, a.item)
    if op == "tailscale-config":
        return tailscale(s, a.item, apply=a.apply)
    if op == "check" and s.host["platform"] == "windows":
        op = "status"
    return observe(s, op, days=a.days, public=not a.origin_only, peer=a.item)


def main(inventory=None, argv=None):
    p = argparse.ArgumentParser(
        description="按主机清单进行只读检查，写操作必须单独确认",
        epilog="host list | info | status | check | storage | layout | network | ssh-check | services | docker | images | monitor | tailscale | caddy | certs | issuers | tcp | http | tls | bootstrap | service | logs | caddy-reload | tailscale-config | upload | download | sync | backup-check",
    )
    p.add_argument("command")
    p.add_argument("verb", nargs="?", default="")
    p.add_argument("--host")
    if inventory is None:
        g = p.add_mutually_exclusive_group()
        g.add_argument("--inventory")
        g.add_argument("--ssh")
        p.add_argument("--platform", default="linux")
    p.add_argument("--purpose", default="default")
    p.add_argument("--group")
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--days", type=int)
    p.add_argument("--port", type=int, default=443)
    p.add_argument("--remote")
    p.add_argument("--user", default="app")
    p.add_argument("--public-key")
    p.add_argument("--item", default="")
    p.add_argument("--action", default="status")
    p.add_argument("--compose")
    p.add_argument("--confirm", default="")
    p.add_argument("--json", action="store_true")
    p.add_argument("--non-interactive", action="store_true")
    p.add_argument("--origin-only", action="store_true")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    a = p.parse_intermixed_args(argv)
    if a.days is not None and a.days < 0:
        p.error("天数不能为负")
    if not 1 <= a.port <= 65535:
        p.error("无效端口")
    if a.verb:
        if a.command == "host":
            a.command = a.verb
        elif a.command == "storage" and a.verb == "status":
            pass
        elif a.command == "tailscale" and a.verb in {
            "ping",
            "peers",
            "routes",
            "dns",
            "netcheck",
            "status",
        }:
            a.command += "-" + a.verb
        elif a.command == "bootstrap":
            a.item = a.verb
        elif a.command in {"tcp", "http", "tls"}:
            try:
                result = (
                    tcp(a.verb, a.port)
                    if a.command == "tcp"
                    else probe(a.verb, a.port)
                    if a.command == "tls"
                    else {"status": http_status(a.verb, port=a.port)}
                )
                print(json.dumps(result))
                return int(result.get("status") == 0)
            except (OSError, ValueError, subprocess.SubprocessError):
                return 1
        else:
            p.error("未知子命令")
    try:
        if getattr(a, "ssh", None):
            require(
                not a.host and a.purpose == "default" and not a.group,
                "直接连接不能混用清单选项",
            )
            servers = [
                Server.direct(a.ssh, a.platform, dict(x.split("=", 1) for x in a.path))
            ]
        else:
            inv = Inventory(inventory or a.inventory or "inventory.toml")
            require(not (a.host and a.group), "不能同时按主机与组筛选")
            keys = (
                [a.host]
                if a.host
                else [
                    name
                    for name, h in inv.hosts.items()
                    if (not a.group or h.get("group") == a.group)
                    and (a.command not in ("caddy", "certs", "issuers") or "caddy" in h)
                ]
            )
            require(keys and (a.host or not a.apply), "需要明确的单一目标")
            servers = [
                Server.from_inventory(
                    inv, k, a.purpose, dict(x.split("=", 1) for x in a.path)
                )
                for k in keys
            ]
        if a.command == "list":
            require(not a.apply, "list 只读")
            print(
                json.dumps([s.name for s in servers])
                if a.json
                else "\n".join(s.name for s in servers)
            )
            return 0
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        p.error("清单、主机、用途或路径错误")

    def work(s):
        try:
            return {**execute(s, a), "host": s.name}
        except (
            ValueError,
            TypeError,
            OSError,
            KeyError,
            subprocess.SubprocessError,
        ) as e:
            reason = type(e).__name__
            if getattr(e, "returncode", None) == 255:
                reason = "ssh"
                for fragment, kind in [
                    (b"timed out", "ssh_timeout"),
                    (b"Permission denied", "ssh_auth"),
                    (b"Host key verification failed", "ssh_host_key"),
                    (b"Could not resolve", "ssh_dns"),
                ]:
                    if fragment in (e.stderr or b""):
                        reason = kind
            return {
                "host": s.name,
                "ok": False,
                "error": reason,
                "code": getattr(e, "returncode", None),
            }

    with ThreadPoolExecutor(5) as pool:
        rows = list(pool.map(work, servers))
    print(json.dumps(rows, ensure_ascii=False, indent=None if a.json else 2))
    return int(any(not r.get("ok", True) for r in rows))


if __name__ == "__main__":
    sys.exit(main())
