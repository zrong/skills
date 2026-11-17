"""旧 policy 迁移为内置档案绑定；完整匹配后才写回，保留其他 TOML 配置。"""

from pathlib import Path
import os
import tempfile

import tomlkit

from imggen.models import ConfigError, ModelPolicy
from imggen.profiles import bind_models, load_profiles


def migrate_config(path: Path, *, dry_run: bool = False) -> bool:
    path = path.expanduser().resolve()
    original = path.read_text(encoding="utf-8")
    try:
        document = tomlkit.parse(original)
    except tomlkit.exceptions.ParseError:
        raise ConfigError("配置 TOML 无效，未修改文件") from None
    providers = document.get("image-generation", {}).get("providers", {})
    if not providers:
        raise ConfigError("配置缺少 image-generation.providers")
    profiles = load_profiles()
    changed = False
    for provider in providers.values():
        endpoints = provider.get("endpoints") or {"default": provider}
        for raw in endpoints.values():
            models = raw.get("models", {})
            if not isinstance(models, dict):
                raise ConfigError("models 必须是模型 ID 到绑定表的映射")
            legacy = any(isinstance(v, dict) and set(v) - {"profile"} for v in models.values())
            if not legacy:
                bind_models(raw, "配置迁移")
                continue
            bindings = {}
            for name, data in models.items():
                if not isinstance(data, dict):
                    raise ConfigError("模型绑定不是 TOML 表")
                if set(data) <= {"profile"}:
                    bindings[name] = dict(data)
                    continue
                old = ModelPolicy.from_dict(name, data, raw.get("adapter"))
                if old.api_model != name:
                    raise ConfigError(f"模型 '{name}' 使用 api_model 映射；请将绑定名称改成实际 ID 后迁移")
                fields = set(ModelPolicy.__dataclass_fields__) - {"name"}
                if set(data) - fields:
                    raise ConfigError(f"模型 '{name}' 存在未知 policy 字段，不能自动迁移")
                matches = [
                    key for key, entry in profiles.items()
                    if ModelPolicy.from_dict(name, entry["policy"]) == old
                ]
                if not matches:
                    raise ConfigError(f"模型 '{name}' 的自定义能力无法匹配内置档案；请先向 Skill 添加档案，未修改文件")
                preferred = [k for k in matches if name in profiles[k].get("migration_ids", [])]
                preferred = preferred or [k for k in matches if name in profiles[k].get("aliases", [])]
                bindings[name] = {"profile": (preferred or sorted(matches))[0]}
            default = raw.get("default_model")
            if default not in bindings:
                raise ConfigError("旧配置 default_model 不在模型绑定中，未修改文件")
            raw["profile"] = bindings.pop(default)["profile"]
            raw["auth"] = raw.get("auth", "x-goog-api-key" if raw.get("adapter") == "gemini" else "bearer")
            del raw["models"]
            if bindings:
                raw["models"] = bindings
            raw.pop("adapter", None)
            bind_models(raw, "迁移后的配置")
            changed = True
    if not changed or dry_run:
        return changed
    # 完整写入当前工作目录下的私有临时文件，再原子替换；无持久密钥备份。
    temporary_dir = Path.cwd() / "outputs/tmp/image-generation/migration"
    temporary_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=temporary_dir, mode="w", encoding="utf-8", delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(tomlkit.dumps(document))
        handle.flush()
        os.fsync(handle.fileno())
    try:
        temporary.chmod(path.stat().st_mode & 0o777)
        if path.read_text(encoding="utf-8") != original:
            raise ConfigError("配置已被其他进程修改，停止迁移")
        try:
            os.replace(temporary, path)
        except OSError:
            raise ConfigError("无法从 outputs 临时目录原子替换配置；请在同一文件系统工作目录执行迁移，原文件未修改") from None
    finally:
        temporary.unlink(missing_ok=True)
    return True
