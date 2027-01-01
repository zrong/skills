"""受信调用者使用的 OpenSSH 原语。远端输出仅供专用解析器处理。"""

import base64
import hashlib
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from .inventory import Inventory, path, require, settings, target


def run(*argv, data=b"", timeout=1800, **kw):
    return subprocess.run(
        argv, input=data, timeout=timeout, capture_output=True, check=True, **kw
    ).stdout


def options(timeout=10):
    require(0 < int(timeout) <= 120, "连接超时无效")
    return [
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ControlPath=none",
        "-o",
        f"ConnectTimeout={int(timeout)}",
    ]


def config(alias):
    lines = run("ssh", "-G", *options(), target(alias)).decode().splitlines()
    return dict(line.split(None, 1) for line in lines if " " in line)


def verify(alias, expected):
    c = config(alias)
    require(
        all(c.get(k) == str(v) for k, v in expected.items())
        and c.get("proxycommand", "none") == "none"
        and c.get("proxyjump", "none") == expected.get("proxyjump", "none")
        and c.get("hostkeyalias") == expected.get("hostkeyalias")
        and c.get("stricthostkeychecking") in ("yes", "true"),
        "SSH 生效配置不匹配",
    )


def rsync_args(
    ssh, source, dest, *, upload=True, flags=("-rt", "--safe-links"), dry_run=True
):
    host = target(ssh[-1])
    remote = path(dest) + ("/" if dest.endswith("/") else "")
    local = str(Path(source).resolve()) + ("/" if str(source).endswith("/") else "")
    pair = [local, host + ":" + remote]
    return [
        "rsync",
        *flags,
        *(["--dry-run"] if dry_run else []),
        "-e",
        shlex.join(ssh[:-1]),
        "--",
        *(pair if upload else pair[::-1]),
    ]


class Server:
    @classmethod
    def from_inventory(cls, inventory, name, purpose="default", overrides=None):
        inv = inventory if isinstance(inventory, Inventory) else Inventory(inventory)
        return cls(name, inv.get(name, overrides), purpose)

    @classmethod
    def direct(cls, alias, platform="linux", overrides=None):
        return cls(
            alias,
            settings(
                {
                    "platform": platform,
                    "layout": overrides or {},
                    "connections": {"default": {"ssh": target(alias)}},
                }
            ),
        )

    def __init__(self, name, host, purpose="default"):
        self.name, self.host, self.purpose = name, host, purpose
        require(purpose in host["connections"], "此主机没有该用途")
        self.route = host["connections"][purpose]
        self.alias = self.route["ssh"]
        self.paths = host["layout"]
        self.checked = False

    def ssh(self, timeout=10):
        r = self.route
        if not self.checked:
            if "expect" in r:
                verify(self.alias, r["expect"])
            if "jump" in r:
                verify(r["expect"]["proxyjump"], r["jump"])
            if "fallback" in r:
                try:
                    run(
                        "ssh",
                        *options(timeout),
                        self.alias,
                        "true",
                        timeout=timeout + 3,
                    )
                except subprocess.CalledProcessError as exc:
                    # 仅网络不可达时尝试，拒绝认证和主机指纹错误
                    if exc.returncode != 255 or not any(
                        x in exc.stderr
                        for x in (
                            b"Connection timed out",
                            b"Operation timed out",
                            b"No route to host",
                            b"Network is unreachable",
                            b"Connection refused",
                        )
                    ):
                        raise
                    require(
                        config(self.alias)["user"] == config(r["fallback"])["user"],
                        "禁止切换账号",
                    )
                    self.alias = r["fallback"]
            checks = []
            if "source" in r:
                checks.append(
                    'test "$(echo "$SSH_CONNECTION" | cut -d" " -f1)" = ' + r["source"]
                )
            if "identity" in r:
                checks.append('test "$(hostname -s)" = ' + r["identity"])
            if "machine_id_file" in r:
                expected = Path(r["machine_id_file"]).expanduser().read_text().strip()
                require(
                    len(expected) == 32
                    and all(x in "0123456789abcdef" for x in expected),
                    "主机标识无效",
                )
                checks.append('test "$(cat /etc/machine-id)" = ' + expected)
            if checks:
                run(
                    "ssh",
                    *options(timeout),
                    self.alias,
                    " && ".join(checks),
                    timeout=timeout + 10,
                )
            self.checked = True
        return ["ssh", *options(timeout), self.alias]

    def run(self, command, *, data=b"", timeout=60):
        return run(
            *self.ssh(),
            command if isinstance(command, str) else shlex.join(command),
            data=data,
            timeout=timeout,
        )

    def script(self, body, timeout=90, *, stdin=b""):
        if self.host["platform"] == "windows":
            text = base64.b64encode(
                (
                    "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'\n"
                    + body
                ).encode("utf-16-le")
            ).decode()
            return self.run(
                "powershell.exe -NoProfile -NonInteractive -EncodedCommand " + text,
                timeout=timeout, data=stdin,
            )
        require(not stdin, "POSIX 脚本已使用标准输入")
        return self.run("sh -se", data=body.encode(), timeout=timeout)

    def sha256(self, remote):
        return self.run(["sha256sum", "--", path(remote)]).split()[0].decode()

    def transfer(self, local, remote, *, upload, apply=False):
        require(local and not Path(local).is_symlink(), "需要有效的本地文件路径")
        local = Path(local).resolve()
        remote = path(remote)
        if upload:
            require(local.is_file(), "上传文件不存在")
        else:
            require(local.parent.is_dir() and not local.is_dir(), "下载位置无效")
        if not apply:
            return {
                "action": "upload" if upload else "download",
                "target": self.name,
                "dry_run": True,
                "local": str(local),
                "remote": remote,
            }
        require(self.host["platform"] in {"linux", "nas"}, "该平台不支持此校验方法")
        if upload:
            blob = local.read_bytes()
            digest = hashlib.sha256(blob).hexdigest()
            self.run(
                f"""set -eu
umask 077
test ! -d {remote}
tmp=$(mktemp {remote}.XXXXXXXX)
trap 'rm -f "$tmp"' EXIT
cat > "$tmp"
test "$(sha256sum "$tmp" | cut -d' ' -f1)" = {digest}
mv -f "$tmp" {remote}""",
                data=blob,
                timeout=7200,
            )
            require(self.sha256(remote) == digest, "上传校验失败")
        else:
            digest = self.sha256(remote)
            blob = self.run(["cat", remote], timeout=7200)
            require(hashlib.sha256(blob).hexdigest() == digest, "下载校验失败")
            with tempfile.NamedTemporaryFile(
                dir=local.parent, delete_on_close=False
            ) as f:
                f.write(blob)
                f.flush()
                os.replace(f.name, local)
        return {"sha256": digest}

    def upload(self, local, remote, **kwargs):
        return self.transfer(local, remote, upload=True, **kwargs)

    def download(self, remote, local, **kwargs):
        return self.transfer(local, remote, upload=False, **kwargs)

    def rsync(self, local, remote, *, upload=True, apply=False):
        return run(
            *rsync_args(
                self.ssh(),
                local,
                remote,
                upload=upload,
                dry_run=not apply,
                flags=("-rtc", "--safe-links", "--itemize-changes"),
            ),
            timeout=7200,
        )
