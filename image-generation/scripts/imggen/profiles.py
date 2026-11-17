"""随包分发的入口能力档案；不按模型家族或 URL 猜测协议。"""

from __future__ import annotations

from copy import deepcopy
from importlib.resources import files
import json
from typing import Any

from imggen.models import ConfigError, ModelPolicy


def load_profiles() -> dict[str, dict[str, Any]]:
    return json.loads(
        files("imggen").joinpath("model_profiles.json").read_text(encoding="utf-8")
    )["profiles"]


def resolve_profile(model: str, profile: str | None = None) -> tuple[str, dict[str, Any]]:
    profiles = load_profiles()
    if profile is not None:
        if not isinstance(profile, str) or not profile:
            raise ConfigError("profile 必须是内置档案名称字符串")
        if profile not in profiles:
            raise ConfigError(f"未知 profile '{profile}'；请先向 Skill 添加入口档案")
        return profile, deepcopy(profiles[profile])
    matches = [key for key, value in profiles.items() if model in value.get("aliases", [])]
    if len(matches) != 1:
        raise ConfigError(
            f"模型 '{model}' 没有唯一的内置档案；请显式指定 profile 或先向 Skill 添加档案"
        )
    key = matches[0]
    return key, deepcopy(profiles[key])


def bind_models(raw: dict[str, Any], label: str) -> tuple[dict[str, ModelPolicy], str, str]:
    legacy_fields = set(ModelPolicy.__dataclass_fields__) - {"name", "adapter"}
    if set(raw) & legacy_fields:
        raise ConfigError(f"{label} 包含旧版能力字段；请迁移到 Skill 内置档案")
    default = str(raw.get("default_model", ""))
    bindings = raw.get("models", {})
    if not isinstance(bindings, dict):
        raise ConfigError(f"{label}.models 必须是模型 ID 到绑定表的映射")
    bindings = dict(bindings)
    if default:
        default_binding = bindings.setdefault(default, {})
        if "profile" in raw:
            if not isinstance(default_binding, dict):
                raise ConfigError(f"{label}.models 的每项必须是绑定表")
            if default_binding.get("profile", raw["profile"]) != raw["profile"]:
                raise ConfigError(f"{label} 默认模型的 profile 声明冲突")
            bindings[default] = {**default_binding, "profile": raw["profile"]}
    if not bindings:
        raise ConfigError(f"{label} 必须提供 default_model 或 models 绑定")
    models: dict[str, ModelPolicy] = {}
    adapters, auths = set(), set()
    for name, binding in bindings.items():
        if not isinstance(binding, dict):
            raise ConfigError(f"{label}.models 的每项必须是绑定表")
        if set(binding) - {"profile"}:
            raise ConfigError(
                f"{label}.models 包含旧版或不支持的模型配置；请迁移为仅含 profile 的绑定，"
                "能力请迁入 Skill 档案；api_model 映射请改为实际模型 ID 绑定"
            )
        _, entry = resolve_profile(str(name), binding.get("profile"))
        policy = ModelPolicy.from_dict(str(name), {**entry["policy"], "api_model": str(name)})
        # 发给服务端的始终是配置中的精确 ID，档案只定义协议与能力。
        models[str(name)] = policy
        adapters.add(policy.adapter)
        auths.add(entry.get("auth", "bearer"))
    if len(adapters) != 1:
        raise ConfigError(f"{label} 混用了不同协议；请拆分 endpoints")
    if len(auths) != 1 and not raw.get("auth"):
        raise ConfigError(f"{label} 档案鉴权不一致；请显式设置 auth 或拆分 endpoints")
    adapter = next(iter(adapters))
    if raw.get("adapter", adapter) != adapter:
        raise ConfigError(f"{label}.adapter 与 profile 不一致；请删除旧 adapter 配置")
    return models, adapter, str(raw.get("auth") or next(iter(auths)))
