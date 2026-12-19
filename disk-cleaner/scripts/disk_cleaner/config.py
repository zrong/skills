"""个人偏好只缩小操作范围。项目配置不得更换授权库。"""

import hashlib
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from .agent_config import load_config

SKILL = Path(__file__).resolve().parents[2]


def read(p):
    return tomllib.loads(p.read_text()) if p.is_file() else {}


def private(p):
    if not p.is_absolute() or p.is_symlink():
        raise ValueError("配置目录必须为本机绝对路径且不能是软链")
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    if p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077:
        raise ValueError(f"请确认目录归属并收紧权限至 700：{p}")
    return p


class Settings:
    def __init__(self, profile=None, config=None):
        home = Path.home()
        for name, default in [
            ("config", ".config"),
            ("state", ".local/state"),
            ("data", ".local/share"),
            ("cache", ".cache"),
        ]:
            p = Path(os.getenv("XDG_" + name.upper() + "_HOME") or home / default)
            setattr(self, name, p / "disk-cleaner")
        doc, src = load_config(SKILL, path=config)
        entry = doc.get("disk_cleaner", {})
        global_file = home / ".agents/agent_config.toml"
        baseline = read(global_file).get("disk_cleaner", {})
        if baseline.get("config_dir"):
            self.config = Path(baseline["config_dir"]).expanduser()
        if not self.config.is_absolute():
            raise ValueError("个人配置目录必须是绝对路径")
        conf = read(self.config / "config.toml")
        machine = os.uname().nodename if hasattr(os, "uname") else ""
        self.profile = (
            profile
            or conf.get("machines", {}).get(machine)
            or conf.get("profile", "default")
        )
        if not re.fullmatch(r"[\w-]+", self.profile):
            raise ValueError("Profile 名称无效")
        chosen = read(self.config / "profiles" / (self.profile + ".toml"))
        if not chosen and self.profile != "default":
            raise ValueError("未找到指定 Profile")
        self.rules = []
        self.protected = [
            self.state,
            self.config,
            self.data,
            self.cache,
            SKILL,
            Path(sys.executable).parent.parent,
        ]
        self.settings = {}
        for layer in [
            conf,
            *[read(f) for f in sorted((self.config / "rules.d").glob("*.toml"))],
            chosen,
        ]:
            self.rules.extend(layer.get("rules", []))
            for key in ("thresholds", "retention", "scan"):
                self.settings.setdefault(key, {}).update(layer.get(key, {}))
            self.protected.extend(
                Path(s).expanduser().absolute() for s in layer.get("protect", [])
            )
        self.protected.extend(
            Path(s).expanduser().absolute()
            for s in baseline.get("protect", []) + entry.get("protect", [])
        )
        for rule in self.rules:
            if (
                not rule.get("name")
                or not rule.get("pattern")
                or rule.get("action", "recommend")
                not in ("protect", "ignore", "recommend")
            ):
                raise ValueError("无效的个人规则")
        self.digest = hashlib.sha256(
            json.dumps(
                [
                    self.profile,
                    self.rules,
                    self.settings,
                    list(map(str, self.protected)),
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()

    def init(self):
        for path in [self.state, self.cache, self.data]:
            private(path)
        return self
