"""只读检查显式指定的本地项目，不执行项目脚本或向远端发请求。"""

from pathlib import Path
import os
import stat
import subprocess
import sys

_DECLARATIONS = {
    "python": (
        "pyproject.toml",
        "requirements.txt",
        "uv.lock",
        "poetry.lock",
        "Pipfile.lock",
    ),
    "node": (
        "package.json",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lock",
    ),
    "go": ("go.mod", "go.sum"),
    "rust": ("Cargo.toml", "Cargo.lock"),
    "swift": ("Package.swift", "Package.resolved"),
    "docker": ("Dockerfile", "compose.yml", "compose.yaml", "docker-compose.yml"),
    "ruby": ("Gemfile", "Gemfile.lock"),
}
_LOCKS = {
    "uv.lock",
    "poetry.lock",
    "Pipfile.lock",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "bun.lock",
    "go.sum",
    "Cargo.lock",
    "Package.resolved",
    "Gemfile.lock",
}


def _dependencies(directory):
    result = []
    for family, names in _DECLARATIONS.items():
        found = [
            name
            for name in names
            if not (directory / name).is_symlink() and (directory / name).is_file()
        ]
        if found:
            result.append(
                {"family": family, "files": found, "locked": bool(set(found) & _LOCKS)}
            )
    return result


def _git(root):
    env = {
        "PATH": "/usr/bin:/bin",
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_PAGER": "cat",
    }
    prefix = [
        "/usr/bin/git",
        "--no-pager",
        "--no-optional-locks",
        "--no-lazy-fetch",
        "-C",
        str(root),
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.untrackedCache=false",
        "-c",
        "submodule.recurse=false",
        "-c",
        "status.submoduleSummary=false",
        "-c",
        "maintenance.auto=false",
        "-c",
        "gc.auto=0",
    ]

    def git(*args, optional=False):
        run = subprocess.run(
            [*prefix, *args],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=12,
        )
        if run.returncode and not optional:
            raise ValueError("Git 无法安全读取仓库状态")
        return run.stdout if not run.returncode else None

    # 仓库根必须匹配，拒绝根据项目内可执行过滤器计算工作树差异。
    top = git("rev-parse", "--show-toplevel").removesuffix(b"\n")
    if top != os.fsencode(root):
        raise ValueError("Git 工作树根目录不匹配")
    entries = git("ls-files", "-z", "--stage").split(b"\0")
    submodules = sum(v.startswith(b"160000 ") for v in entries)
    tracked = len(entries) - 1
    unknown = git("ls-files", "-z", "--others", "--exclude-standard").count(b"\0")
    worktrees = git("worktree", "list", "--porcelain", "-z").split(b"\0")
    changed = None
    keys = git("config", "--name-only", "--null", "--list").lower().split(b"\0")
    filters = any(k.startswith(b"filter.") for k in keys)
    if not filters:
        changed = git(
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=no",
            "--ignore-submodules=all",
            "--no-renames",
        ).count(b"\0")
    branch = git("symbolic-ref", "--quiet", "HEAD", optional=True)
    ahead = behind = None
    upstream = "无上游" if branch else "分离 HEAD"
    configured = (
        git("for-each-ref", "--format=%(upstream)", os.fsdecode(branch.strip()))
        if branch
        else None
    )
    if configured and configured.strip():
        counts = git(
            "rev-list", "--left-right", "--count", "HEAD...@{upstream}", optional=True
        )
        if counts:
            ahead, behind = map(int, counts.split())
            upstream = "本地跟踪引用"
        else:
            upstream = "上游引用缺失"
    return {
        "tracked": tracked,
        "untracked": unknown,
        "changed": changed,
        "filters_skipped": filters,
        "submodules": submodules,
        "submodule_contents": "未递归检查",
        "worktrees": sum(v.startswith(b"worktree ") for v in worktrees),
        "linked_worktree": git("rev-parse", "--path-format=absolute", "--git-dir")
        != git("rev-parse", "--path-format=absolute", "--git-common-dir"),
        "is_submodule": bool(
            git("rev-parse", "--show-superproject-working-tree").strip()
        ),
        "ahead": ahead,
        "behind": behind,
        "upstream": upstream,
        "lfs": "远端可恢复性未知",
        "remote_checked": False,
    }


def inspect(path: Path) -> dict:
    path = Path(path).expanduser().absolute()
    if (
        path.parts[1:2] in (("Volumes",), ("Network",), ("net",))
        or path.resolve(strict=True) != path
    ):
        raise ValueError("请选择可信本地路径，不接受软链或外部挂载")
    s = path.stat()
    if not (stat.S_ISREG(s.st_mode) or stat.S_ISDIR(s.st_mode)):
        raise ValueError("只支持普通文件和目录")
    name = path.name.casefold()
    directory = path if path.is_dir() else path.parent
    kind = "unknown"
    advice = "核实使用方及唯一副本，不自动判断为可删除"
    repo = None
    status = "ok"
    if name.endswith(
        (
            ".qcow2",
            ".vmdk",
            ".vhd",
            ".vhdx",
            ".raw",
            ".vdi",
            ".vmwarevm",
            ".sparsebundle",
            ".pvm",
            ".hdd",
        )
    ):
        kind = "virtual_disk"
        advice = "仅通过虚拟机或容器管理工具回收，不能直接删除磁盘文件"
    elif (
        name.endswith(
            (".db", ".sqlite", ".sqlite3", "-wal", "-shm", "-journal", ".mdb", ".ibd")
        )
        or name in ("postgresql", "mysql", "pgdata", "mongodb")
        or (directory / "PG_VERSION").exists()
    ):
        kind = "database"
        advice = "用数据库原生工具备份并验证恢复，保留日志和伴随文件"
    elif name.endswith((".app", ".photoslibrary", ".imovielibrary", ".framework")):
        kind = "application"
        advice = "区分应用本体与用户资料，检查卸载或迁移方式"
    elif name in (".venv", "venv", "node_modules", ".build", "target", "dist", "build"):
        kind = "project_output"
        directory = path.parent
        advice = "确认源码、依赖锁、私有包和本地修改，单凭目录名无法保证可重建"
    if path.is_dir() and (path / ".git").exists():
        kind = "git"
        advice = "保留本地独有提交、未跟踪文件和子模块。使用 Git 管理工作树，先验证上游与 LFS 资源"
        if (
            (path / ".git").is_symlink()
            or path.stat().st_uid != os.getuid()
            or sys.platform not in ("darwin", "linux")
        ):
            status = "partial"
        else:
            try:
                repo = _git(path)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                status = "partial"
    return {
        "status": status,
        "path": str(path),
        "kind": kind,
        "protected": True,
        "advice": advice,
        "dependencies": _dependencies(directory),
        "git": repo,
    }
