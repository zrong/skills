"""远端受控脚本。输入为本地 docker save 按 ID 生成的无标签压缩流。"""

import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile


def check(ok):
    if not ok:
        raise ValueError("镜像校验失败")


def docker(*args, stdin=None):
    return (
        subprocess.run(
            ["docker", *args],
            stdin=stdin,
            capture_output=True,
            timeout=1800,
            check=True,
        )
        .stdout.decode()
        .strip()
    )


def fingerprint(stream, untagged=False):
    with tarfile.open(fileobj=stream, mode="r:*") as tar:
        (item,) = json.load(tar.extractfile("manifest.json"))
        if untagged:
            check(not item.get("RepoTags"))
            if "index.json" in tar.getnames():
                for entry in json.load(tar.extractfile("index.json"))["manifests"]:
                    notes = entry.get("annotations", {})
                    check(
                        not notes.get("org.opencontainers.image.ref.name")
                        and not notes.get("io.containerd.image.name")
                    )
        data = tar.extractfile(item["Config"]).read()
        config = json.loads(data)
        return (
            hashlib.sha256(data).digest(),
            config["os"] + "/" + config["architecture"],
            config["rootfs"]["diff_ids"],
        )


def verify(image, expected, directory):
    (record,) = json.loads(docker("image", "inspect", image))
    check(record["RootFS"]["Layers"] == expected[2])
    if record["Id"] != "sha256:" + expected[0].hex():
        # containerd 可能以清单而非配置的摘要作为镜像 ID。
        with tempfile.TemporaryFile(dir=directory) as target:
            subprocess.run(
                ["docker", "image", "save", record["Id"]],
                stdout=target,
                stderr=subprocess.PIPE,
                timeout=1800,
                check=True,
            )
            target.seek(0)
            check(fingerprint(target) == expected)


def present(tag):
    return bool(docker("image", "ls", "--no-trunc", "-q", tag))


def receive(directory, tag, platform, checksum, source):
    arch = docker("info", "--format", "{{.OSType}}/{{.Architecture}}")
    check(arch.replace("x86_64", "amd64").replace("aarch64", "arm64") == platform)
    with tempfile.TemporaryFile(dir=directory) as archive:
        digest = hashlib.sha256()
        while True:
            block = source.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
            archive.write(block)
        check(digest.hexdigest() == checksum)
        archive.seek(0)
        expected = fingerprint(archive, untagged=True)
        check(expected[1] == platform)
        if present(tag):
            verify(tag, expected, directory)
            return "unchanged"
        archive.seek(0)
        result = docker("image", "load", stdin=archive)
        match = re.fullmatch(r"Loaded image ID: (sha256:[a-f0-9]{64})", result)
        check(match)
        image = match.group(1)
        verify(image, expected, directory)
        check(not present(tag))
        docker("image", "tag", image, tag)
        verify(tag, expected, directory)
        return "loaded"


if __name__ == "__main__":
    print(receive(*sys.argv[1:], sys.stdin.buffer))
