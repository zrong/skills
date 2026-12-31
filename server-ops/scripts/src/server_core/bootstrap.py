"""仅初始化授权的新机。已有配置不同即停止，绝不格式化或自动迁移。"""

import json
from pathlib import Path
import re
from .inventory import require
from .operations import observe

COMPONENTS = ("dirs", "time", "account", "docker", "tailscale", "caddy", "logs")


def script(server, component, user="app", key=None):
    require(
        server.host["platform"] == "linux" and component in COMPONENTS,
        "仅支持 Linux 新机",
    )
    p = server.paths
    require(re.fullmatch("[a-z][a-z0-9_-]{0,30}", user) and user != "root", "账号无效")
    head = """set -eu
. /etc/os-release
case "$ID" in ubuntu|debian) ;; *) exit 2;; esac
test "$(id -u)" = 0
export DEBIAN_FRONTEND=noninteractive
write_new() {
    test ! -L "$1"
    if test -e "$1"; then cmp -s - "$1"; else (set -C; cat > "$1"); fi
}
"""
    if component in ("dirs", "docker", "logs"):
        head += "mountpoint -q " + p["root"] + "\n"
    if component == "dirs":
        return head + "\n".join(
            f"test ! -L {v}; test -d {v} || install -m 0750 -d {v}"
            for k, v in p.items()
            if k != "root"
        )
    if component == "time":
        return head + "timedatectl set-ntp true\ntimedatectl show -p NTP\n"
    if component == "account":
        require(
            key and re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+", key),
            "需要有效的 Ed25519 公钥",
        )
        return (
            head
            + f"""printf '%s\\n' '{key}' | ssh-keygen -lf - >/dev/null
getent passwd {user} >/dev/null || useradd -m -s /bin/bash {user}
test "$(getent passwd {user} | cut -d: -f6)" = /home/{user}
test ! -L /home/{user}/.ssh
install -d -m700 -o {user} -g {user} /home/{user}/.ssh
f=/home/{user}/.ssh/authorized_keys
test ! -L "$f"
umask 077
grep -qxF '{key}' "$f" 2>/dev/null || echo '{key}' >> "$f"
chown {user}:{user} "$f"
chmod 600 "$f"
visudo -c >/dev/null
usermod -aG sudo {user}
"""
        )
    if component == "docker":
        config = json.dumps({"data-root": p["docker"], "log-driver": "local"})
        return (
            head
            + f"""for dir in /var/lib/docker /var/lib/containerd; do test ! -d "$dir" || test -z "$(ls -A "$dir")"; done
mkdir -p /etc/docker /etc/containerd
write_new /etc/docker/daemon.json <<'EOF'
{config}
EOF
write_new /etc/containerd/config.toml <<'EOF'
version = 2
root = "{p["containerd"]}"
EOF
for unit in docker containerd; do
    mkdir -p /etc/systemd/system/$unit.service.d
    write_new /etc/systemd/system/$unit.service.d/storage.conf <<'EOF'
[Unit]
RequiresMountsFor={p["root"]}
[Service]
ExecStartPre=/usr/bin/mountpoint -q {p["root"]}
EOF
done
systemctl daemon-reload
apt-get install -y docker.io containerd
systemctl enable --now containerd docker
test "$(docker info --format '{{{{.DockerRootDir}}}}')" = {p["docker"]}
"""
        )
    if component == "logs":
        return (
            head
            + f"""apt-get install -y logrotate
write_new /etc/logrotate.d/server-app <<'EOF'
{p["logs"]}/*.log {{
    daily
    rotate 14
    missingok
    compress
    notifempty
}}
EOF
logrotate -d /etc/logrotate.d/server-app
"""
        )
    service = "tailscaled" if component == "tailscale" else component
    return (
        head
        + f"apt-get install -y {component}\nsystemctl enable --now {service}\nsystemctl is-active {service}"
    )


def bootstrap(server, component, apply=False, user="app", keyfile=None):
    info = observe(server, "bootstrap-check")
    if component == "check":
        return info
    key = " ".join(Path(keyfile).read_text().strip().split()[:2]) if keyfile else None
    body = script(server, component, user, key)
    if not apply:
        return dict(info, plan=component, layout=server.paths)
    server.run("sudo -n sh -se", data=body.encode(), timeout=900)
    return observe(server, "bootstrap-check")
