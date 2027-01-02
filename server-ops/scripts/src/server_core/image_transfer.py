"""按平台清单摘要中转单个 Docker 镜像，避免隐式覆盖标签。"""

import argparse
import gzip
import hashlib
import json
import re
import shlex
import subprocess
import tempfile
from pathlib import Path

from . import Server, require, run
from .inventory import path


def validate(repository, tag, digest, platform):
    require(
        re.fullmatch(
            r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*",
            repository,
        ),
        "镜像名无效",
    )
    require(re.fullmatch(r"v?[0-9][A-Za-z0-9._-]{0,127}", tag), "需要明确版本标签")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", digest), "需要平台清单摘要")
    require(platform in ("linux/amd64", "linux/arm64"), "不支持的平台")


def transfer(node, repository, tag, digest, platform, *, apply=False, pull=False):
    validate(repository, tag, digest, platform)
    require(node.host["platform"] in ("linux", "nas"), "需要 Linux 或 NAS")
    remote_tmp = path(node.paths["tmp"])
    if not apply:
        return {"status": "plan", "pull": pull, "platform": platform}
    source = repository + "@" + digest
    if pull:
        run("docker", "pull", "--platform", platform, source)
    (meta,) = json.loads(run("docker", "image", "inspect", source))
    require(meta["Os"] + "/" + meta["Architecture"] == platform, "源平台不符")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", meta["Id"]), "镜像 ID 无效")
    folder = Path.cwd() / "outputs/tmp/server-ops"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=folder) as stream:
        with gzip.GzipFile(fileobj=stream, mode="wb", compresslevel=1) as archive:
            with subprocess.Popen(
                ["docker", "image", "save", meta["Id"]],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as proc:
                while block := proc.stdout.read(1024 * 1024):
                    archive.write(block)
                require(proc.wait() == 0, "导出失败")
        stream.seek(0)
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        stream.seek(0)
        script = Path(__file__).with_name("_image_import.py").read_text()
        cmd = shlex.join(
            [
                "python3",
                "-IB",
                "-c",
                script,
                remote_tmp,
                repository + ":" + tag,
                platform,
                checksum,
            ]
        )
        result = subprocess.run(
            [*node.ssh(), cmd],
            stdin=stream,
            capture_output=True,
            timeout=7200,
            check=True,
        )
        status = result.stdout.decode().strip()
        require(status in ("loaded", "unchanged"), "导入结果未知")
        return {"status": status, "platform": platform, "sha256": checksum}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("inventory", "host", "repository", "tag", "digest", "platform"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--purpose", default="default")
    for name in ("apply", "pull", "non-interactive"):
        parser.add_argument("--" + name, action="store_true")
    a = parser.parse_args(argv)
    try:
        node = Server.from_inventory(a.inventory, a.host, a.purpose)
        print(
            json.dumps(
                transfer(
                    node,
                    a.repository,
                    a.tag,
                    a.digest,
                    a.platform,
                    apply=a.apply,
                    pull=a.pull,
                )
            )
        )
    except Exception:
        print(json.dumps({"status": "error", "stage": "image_transfer"}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
