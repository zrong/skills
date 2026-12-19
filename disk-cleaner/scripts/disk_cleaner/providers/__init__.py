"""内置分类与用户规则只生成建议，删除统一交给安全执行器。"""

import fnmatch
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# 固定目录可按内容复核。涉及原生应用状态的目录只给建议。
HOME_RULES = {
    ".cache/uv": ("python", "中", "依赖缓存，优先 uv cache prune"),
    ".cache/pip": ("python", "中", "可重新下载"),
    "Library/Caches/pip": ("python", "中", "可重新下载"),
    ".cache/go-build": ("go", "低", "重新编译"),
    "Library/Caches/go-build": ("go", "低", "重新编译"),
    "Library/Caches/Homebrew/downloads": ("homebrew", "中", "重新下载"),
    ".npm/_cacache": ("node", "中", "重新下载依赖"),
    "Library/Caches/ms-playwright": ("browser", "高", "需要重新安装浏览器"),
    "Library/Developer/Xcode/DerivedData": ("xcode", "中", "重新构建和索引"),
    "Library/Caches/Google": ("browser", "中", "请在浏览器内清理"),
    "Library/Caches/Microsoft Edge": ("browser", "中", "请在浏览器内清理"),
    ".codex/sessions": ("agent", "不可重建", "先核对恢复需求"),
    "Library/Logs": ("system", "不可重建", "保留排障证据"),
    ".cache/huggingface": ("media", "高", "模型需确认授权及来源"),
    "Library/Group Containers/HUAQ24HBR6.dev.orbstack": (
        "docker",
        "不可重建",
        "只用容器工具管理",
    ),
}
NAMES = {
    "node_modules": "node",
    ".venv": "python",
    "outputs": "agent",
    ".git": "git",
    "DerivedData": "xcode",
    ".build": "build",
    "__pycache__": "python",
    "dist": "build",
    "build": "build",
    "target": "build",
    ".gradle": "build",
    "Caches": "system",
    "Cache": "browser",
    ".cache": "system",
    "Movies": "media",
    "Downloads": "generic",
    "tmp": "generic",
    "Library": "system",
    "Applications": "applications",
}


def matches(path, pattern):
    return fnmatch.fnmatchcase(str(path), os.path.expanduser(pattern))


def protected(cfg, paths):
    guards = set(cfg.protected)
    for rule in cfg.rules:
        pattern = rule["pattern"]
        hits = [p for p in paths if matches(p, pattern)]
        if rule.get("action") in ("protect", "ignore") or rule.get("protect_accepted"):
            guards.update(hits)
        count = int(rule.get("keep_latest", 0))
        if count > 0:
            for parent in {p.parent for p in hits}:
                ordered = sorted(
                    (p for p in parent.iterdir() if matches(p, pattern)),
                    key=lambda x: x.stat().st_mtime_ns,
                    reverse=True,
                )
                guards.update(ordered[:count])
        if rule.get("keep_days"):
            guards.update(
                p
                for p in hits
                if time.time() - p.stat().st_mtime < rule["keep_days"] * 86400
            )
    return sorted(guards)


def candidates(data, cfg):
    fixed = {Path.home() / p: v for p, v in HOME_RULES.items()}
    result = []
    for item in data.get("directories", []):
        p = Path(item["path"])
        if not item["allocated_bytes"]:
            continue
        active = next((r for r in cfg.rules if matches(p, r["pattern"])), None)
        if p not in fixed and p.name not in NAMES and not active:
            continue
        provider, cost, why = fixed.get(
            p, (NAMES.get(p.name, "project"), "待核", "需要检查项目引用、版本和备份")
        )
        if active:
            why = active["name"]
        precise = (
            p in fixed
            and provider in ("go", "homebrew", "node", "python")
            and not active
        )
        blocked = (
            any(g == p or g in p.parents for g in cfg.protected)
            or any(
                r.get("action") in ("protect", "ignore") and matches(p, r["pattern"])
                for r in cfg.rules
            )
            or p.name == ".git"
        )
        if blocked:
            precise = False
        if active and any(matches(parent, active["pattern"]) for parent in p.parents):
            continue
        if (
            not active
            and p not in fixed
            and (
                item["allocated_bytes"] < 100_000_000
                or any(x in p.parts[:-1] for x in ("node_modules", ".git", ".venv"))
            )
        ):
            continue
        result.append(
            dict(
                **item,
                provider=provider,
                cost=cost,
                reason=why,
                action="purge" if precise else "review",
                risk="protected"
                if blocked
                else ("low" if cost == "低" else "medium")
                if precise
                else "high",
                estimated_max_bytes=item["allocated_bytes"] if precise else None,
            )
        )
    return sorted(
        result,
        key=lambda x: (
            x["action"] == "review",
            x["cost"] != "低",
            -x["allocated_bytes"],
        ),
    )


def detect():
    return {
        name: bool(shutil.which(name))
        for name in (
            "docker",
            "git",
            "uv",
            "npm",
            "go",
            "brew",
            "xcodebuild",
            "lsof",
            "tmutil",
        )
    }


def native():
    result = {}

    def run(name, cmd):
        try:
            p = subprocess.run(
                cmd, capture_output=True, text=True, timeout=6, stdin=subprocess.DEVNULL
            )
            result[name] = (
                p.stdout.splitlines()[:60]
                if not p.returncode
                else {"unavailable": p.returncode}
            )
        except (OSError, subprocess.TimeoutExpired):
            result[name] = {"unavailable": True}

    if sys.platform == "darwin":
        run(
            "snapshots",
            ["/usr/sbin/diskutil", "apfs", "listSnapshots", "/System/Volumes/Data"],
        )
        run("time_machine", ["/usr/bin/tmutil", "listlocalsnapshots", "/"])
    if shutil.which("docker") and not os.getenv("DOCKER_HOST"):
        try:
            host = subprocess.check_output(
                [
                    "docker",
                    "context",
                    "inspect",
                    "--format",
                    "{{.Endpoints.docker.Host}}",
                ],
                text=True,
                timeout=3,
                stderr=subprocess.DEVNULL,
            ).strip()
            if host.startswith("unix://"):
                run("docker", ["docker", "system", "df"])
                run("containers", ["docker", "ps", "-a", "--format", "{{.Image}}"])
                run(
                    "images",
                    [
                        "docker",
                        "image",
                        "ls",
                        "--format",
                        "{{.Repository}}:{{.Tag}} {{.Size}}",
                    ],
                )
        except (OSError, subprocess.SubprocessError):
            result["docker"] = {"unavailable": True}
    return result


def suggestions(changes):
    rules = [
        ("spine", "检查历史验收帧，保护已验收版本及可编辑工程"),
        ("cache", "观察清理后反弹，检查重复下载"),
        ("outputs", "区分交付物与中间件，核查已结束的任务"),
        ("docker", "按镜像引用及回滚版本制定保留策略"),
        ("node_modules", "检查锁文件与依赖复用"),
        (".build", "检查历史构建副本"),
    ]
    return [
        dict(
            path=c["path"],
            advice=next(
                (v for k, v in rules if k in c["path"].lower()),
                "比较子目录增长并核实来源",
            ),
        )
        for c in changes
        if c["growth_bytes"] > 100_000_000
    ][:20]
