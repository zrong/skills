"""只读下载并比对，不记录外部命令输出，不触发删除。"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile

from .archive import _hash, _path, _boundary, _rules
from .agent_config import find_skill_scripts


def verify_remote(
    source: Path,
    provider: str,
    target: str,
    key: str,
    *,
    confirm=False,
    protected=(),
    rules=(),
):
    src = _path(source)
    _boundary(src, protected)
    _rules(src, rules)
    if provider not in {"object-storage", "filebrowser"} or not src.is_file():
        raise ValueError("仅验证普通文件与已支持的远端服务")
    if any(
        not v
        or v.startswith("-")
        or any(c in v for c in ("?", "#", "://", "\n", "\r"))
        or ".." in Path(v).parts
        for v in (target, key)
    ):
        raise ValueError("请指定目标名和对象路径，不能传入链接或选项")
    if not confirm:
        return {"status": "dry_run", "provider": provider, "download_required": True}
    scripts = find_skill_scripts(provider, cwd=Path.home(), env={})
    scratch = _path(Path.cwd() / "outputs/tmp/disk-cleaner")
    scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        dst = Path(folder) / "copy"
        env = dict(
            os.environ,
            UV_PROJECT_ENVIRONMENT=str(Path(folder) / "venv"),
            PYTHONPYCACHEPREFIX=str(Path(folder) / "pycache"),
            UV_CACHE_DIR=str(Path(folder) / "uv-cache"),
        )
        args = (
            ["get", key, str(dst), "--source", target]
            if provider == "filebrowser"
            else ["download", key, "--target", target, "--output", str(dst)]
        )
        cmd = [
            "uv",
            "run",
            "--frozen",
            "--project",
            str(scripts),
            provider,
            "--non-interactive",
            "--config",
            str(Path.home() / ".agents/agent_config.toml"),
            *args,
            "--json",
        ]
        try:
            subprocess.run(
                cmd,
                env=env,
                cwd=folder,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                check=True,
                timeout=1800,
            )
        except (OSError, subprocess.SubprocessError):
            raise ValueError("远端下载失败，请检查目标、权限及网络") from None
        match = dst.is_file() and not dst.is_symlink() and _hash(dst) == _hash(src)
        return {
            "status": "verified" if match else "failed",
            "match": match,
            "provider": provider,
        }
