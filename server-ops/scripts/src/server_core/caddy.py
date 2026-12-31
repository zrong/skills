from pathlib import Path
import json
import shlex
from .inventory import path, require
from .tls import compare


def inspect(server, action="caddy", days=None, public=True):
    c = server.host.get("caddy")
    require(c is not None, "未配置 Caddy")
    code = (
        Path(__file__).with_name("audit.py").read_text()
        + f"\nprint(json.dumps(audit({c!r},{action!r})))\n"
    )
    result = json.loads(server.run("python3 -IB -", data=code.encode(), timeout=120))
    return compare(result, days, public) if action == "certs" else result


def reload(server, previous, *, apply=False):
    """只处理已经暂存的配置，拒绝自动覆盖主文件。"""
    c = server.host["caddy"]
    config = path(c.get("config", "/etc/caddy/Caddyfile"))
    previous = path(previous)
    require(previous != config, "回退配置须独立")
    prefix = (["sudo", "-n"] if c.get("sudo") else []) + (
        ["docker", "exec", c["container"]] if c.get("container") else []
    )

    def cmd(action, file):
        return shlex.join(
            prefix + ["caddy", action, "--config", file, "--adapter", "caddyfile"]
        )

    plan = [cmd("validate", p) for p in [previous, config]] + [cmd("reload", config)]
    if not apply:
        return {"plan": plan, "rollback": cmd("reload", previous)}
    for step in plan[:2]:
        server.run(step)
    try:
        server.run(plan[-1])
        result = inspect(server)
        require(result["ok"], "运行策略与磁盘不一致")
        return result
    except Exception:
        server.run(cmd("reload", previous))
        raise
