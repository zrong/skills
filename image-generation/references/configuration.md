# 连接配置与内置模型档案

## 最简连接

```toml
[image-generation]
default_provider = "my-service"

[image-generation.providers.my-service]
base_url = "https://images.example.invalid/v1"
api_key_env = "IMAGE_API_KEY"
default_model = "gpt-image-2.6-all"
```

此精确 ID 匹配 API易入口档案。其他服务即使 ID 相近，也要核对实际协议。provider 是自定义连接名，不用于推导模型能力。完整多入口示例见 [配置骨架](../agent_config.example.toml)。单入口在 CLI 中名为 `default`；多入口用 `default_endpoint` 选择。

`default_model` 自动成为允许调用的模型。已知精确 ID 唯一匹配时可省略 `profile`；网关别名使用 `profile = "hc88-gpt-image-group"` 等显式绑定。profile 是能力档案名，实际请求仍发送 default_model 或 `-m` 选择的配置 ID。

需要其他模型时添加 `models."实际模型ID"` 表，只含可选 `profile`。不同协议拆分 endpoints；同一 endpoint 的所有绑定必须共用 adapter。auth 默认来自档案，可显式覆盖 `bearer` 或 `x-goog-api-key`；timeout 和 headers 保留为可选连接参数。adapter 可省略，若保留则必须与档案一致。

## 能力档案的唯一来源

包内 `scripts/imggen/model_profiles.json` 随 Skill 独立分发。每个档案包含 description、精确 aliases、默认 auth 和 policy；policy 保存 adapter、operations、capabilities、可接受取值、数量上限与协议 options。用 `imggen profiles` 查看档案目录。

aliases 只收录已确认的精确模型 ID；存在多个匹配或没有匹配时要求显式 profile。模型家族名、URL 和 provider 名称都不能推断能力。网关组名不自动绑定原厂档案。首批档案从已有入口配置与历史验证提取，不构成所有同名模型或未来版本的能力保证。

新增兼容模型时，先核对服务契约，再新增内置档案或显式绑定已确认兼容的已有档案。policy 中不存用户 Key、URL 或本机路径。用户配置不再承载 capabilities、options 或 api_model；绑定表名就是实际请求 ID。新增动态参数或协议仍须扩展实现及测试。

## 旧格式迁移

```bash
uv run --project {SCRIPTS_DIR} imggen migrate-config --config PATH --dry-run --non-interactive
uv run --project {SCRIPTS_DIR} imggen migrate-config --config PATH --non-interactive
```

迁移逐模型比较全部能力与请求编码选项，仅在可精确匹配时替换为 profile。自定义能力、未知字段或 api_model 映射无法准确迁移时直接报错，保留原文件；api_model 需先将本地绑定名改成实际 ID，并同步默认模型和调用处。所有模型处理成功后才写回。凭据、鉴权、其他 section 和文件权限保持，重复执行不改写。命令不联网、不回显配置内容。

## 配置发现与凭据

显式 `--config` 最高优先，其次 `IMAGEGEN_CONFIG`。自动发现依次为当前工作目录、Skill 目录、最近 Git 根目录、`~/.agents/agent_config.toml`；命中首个文件停止，不合并。命中文件缺少 section 时可显式选择全局配置。

凭据读取顺序保持：endpoint 的 api_key_env 优先于 api_key（字面值或 `${ENV_NAME}`）；只有显式 `api_key = "@provider"` 才引用同 provider 的 api_key_env 或 api_key，前者优先。缺失环境变量不回退，不跨 provider 借用。单入口直接使用 provider 下的同名字段。示例直接 Key 使用空字符串，真实凭据不进入仓库或日志。

`imggen list` 仅验证本地绑定；`imggen models` 仅诊断远端目录。生成、编辑和路由命中需独立实测。模型选择遵循 SKILL.md：默认优先，同 provider 可按能力选其他已配置入口；显式模型不静默替换，CLI 不自动 fallback。
