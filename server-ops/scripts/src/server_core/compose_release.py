"""通过私有清单只读核对 Compose 实例和上游稳定版。"""

import argparse
import json
import os
import re
import subprocess

from . import Server, require
from .inventory import SAFE, path

_PROBE = r"""
cd "$directory"
test "$(pwd -P)" = "$directory"
configured=$(docker compose config --format json | python3 -IB -c '
import json, sys
print(json.load(sys.stdin)["services"][sys.argv[1]]["image"])
' "$service")
cid=$(docker compose ps --all --quiet "$service")
case "$cid" in ''|*[!0-9a-f]*) exit 1 ;; esac
iid=$(docker container inspect --format '{{.Image}}' "$cid")
version=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.version"}}' "$iid")
meta=$(docker container inspect --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}
{{index .Config.Labels "com.docker.compose.service"}}
{{.Config.Image}}
{{.Image}}
{{.State.Status}}
{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid")
printf '%s\n' "$configured" "$meta" "$version"
"""


def version_key(value, suffix, *, short=False):
    if short and re.fullmatch(r"v?[0-9]{1,8}\.[0-9]{1,8}", value):
        value += ".0"
    match = re.fullmatch(
        r"v?([0-9]{1,8})\.([0-9]{1,8})\.([0-9]{1,8})" + re.escape(suffix), value
    )
    require(match, "需要稳定版本号")
    return tuple(map(int, match.groups()))


def inspect_release(
    node, stack, service, image, suffix, *, short=False, channels=("stable", "latest")
):
    require(node.host["platform"] in ("linux", "nas"), "平台不支持")
    require(SAFE.fullmatch(stack) and SAFE.fullmatch(service), "目录或服务名无效")
    directory = path(f"{node.paths['app']}/{stack}")
    data = node.script(
        f"directory={directory}\nservice={service}\n" + _PROBE, timeout=30
    )
    configured, workdir, actual, ref, iid, state, health, version = (
        data.decode().splitlines()
    )
    require(workdir == directory and actual == service, "实例不符")
    require(state == "running" and health in ("healthy", "none"), "服务未就绪")
    require(configured == ref and ref.startswith(image + ":"), "镜像不符")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", iid), "镜像标识无效")
    tag = ref[len(image) + 1 :]
    current = version_key(version, suffix, short=short)
    floating = tag in channels
    require(
        floating or version_key(tag, suffix, short=short) == current,
        "镜像标签和版本不符",
    )
    return {
        "image": ref,
        "image_id": iid,
        "current": version.removeprefix("v"),
        "floating": floating,
        "health": health,
    }


def latest_release(repo, suffix, *, short=False):
    # 只检查官方发布页第一次跳转，不跟随外部地址，不读取个人 curl 配置。
    base = f"https://github.com/{repo}/releases/"
    redirect = subprocess.run(
        [
            "curl",
            "-q",
            "--silent",
            "--fail",
            "--head",
            "--max-time",
            "12",
            "--output",
            os.devnull,
            "--write-out",
            "%{redirect_url}",
            base + "latest",
        ],
        capture_output=True,
        check=True,
        timeout=15,
    ).stdout.decode()
    require(redirect.startswith(base + "tag/v"), "发布地址不符")
    version = redirect.removeprefix(base + "tag/")
    version_key(version, suffix, short=short)
    return version.removeprefix("v")


def compare_release(current, latest, suffix="", *, short=False):
    installed = version_key(current, suffix, short=short)
    target = version_key(latest, suffix, short=short)
    if installed == target:
        return "up_to_date"
    return "update_available" if installed < target else "ahead"


def check_cli(
    *,
    service,
    image,
    repo,
    suffix="",
    short=False,
    channels=("stable", "latest"),
    companion=None,
    argv=None,
):
    """由服务 Skill 指定官方仓库和版本格式，调用方显式选择唯一实例。"""
    parser = argparse.ArgumentParser(
        description=f"只读检查 {service} 的 Compose 镜像版本"
    )
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--purpose", default="default")
    parser.add_argument(
        "--stack", required=True, help="清单 app 根下的单层 Compose 目录名"
    )
    parser.add_argument("--service", default=service)
    parser.add_argument("--current-only", action="store_true", help="跳过上游查询")
    parser.add_argument("--non-interactive", action="store_true")
    args = parser.parse_args(argv)
    report = {"status": "error", "stage": "inventory"}
    try:
        node = Server.from_inventory(args.inventory, args.host, args.purpose)
        report["stage"] = "instance"
        options = {"short": short, "channels": channels}
        report.update(
            inspect_release(node, args.stack, args.service, image, suffix, **options)
        )
        if companion:
            report["stage"] = "companion"
            paired = inspect_release(node, args.stack, *companion, suffix, **options)
            report["companion"] = paired
            require(paired["current"] == report["current"], "关联服务版本不一致")
        if args.current_only:
            report["status"] = "current_only"
        else:
            report["stage"] = "upstream"
            latest = latest_release(repo, suffix, short=short)
            report["latest"] = latest
            report["status"] = compare_release(
                report["current"], latest, suffix, short=short
            )
        del report["stage"]
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        subprocess.SubprocessError,
    ):
        # 清单、SSH、Docker 和网络异常可能携带私有配置。
        print(json.dumps(report))
        return 1
    print(json.dumps(report))
    return 0
