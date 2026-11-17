# 配置与调用边界

## 当前结构与凭据

完整可分发模板见 `../agent_config.example.toml`，包含 OpenAI、Gemini、Seedream 三种 endpoint。provider 名任意；示例域名 `.invalid`、环境变量和 `api_model` 占位符必须替换，不能直接当生产配置使用。可只保留需要的入口，也可分为多个 provider；没有强制使用哪家服务或哪两个模型的规则。

配置层级为 `image-generation.providers.<provider>.endpoints.<endpoint>.models."<精确本地ID>"`。`default_provider`、`default_endpoint`、`default_model` 分别决定默认项。模型 `api_model` 可映射不同远端 ID；不配置则原样发送本地 ID，包括包含斜杠的网关别名。

模板的 GPT Image 2.6、Nano Banana 2.1 和 Seedream policy 是可编辑示例，不能代表同名模型所有服务通道的能力。必须按实际服务协议、版本和参数限制调整；新模型无需加入代码中的名称列表。

凭据优先级：

1. endpoint 的 `api_key_env`：必须已设置，不回退其他 Key。
2. endpoint 的 `api_key`：字面值或 `${ENV_NAME}` 环境变量引用。
3. 仅显式 `api_key = "@provider"` 才读取同 provider 的 `api_key_env` 或 `api_key`，前者优先。provider 不得再引用 `@provider`。

provider 的 Key 用于同一服务的多个协议入口，配置只保存一次。不会跨 provider 借用，也不会因环境变量缺失静默改用另一个 endpoint。示例只放环境变量名称或空字面值；已获授权保存在实际本地配置的 Key 不进入提交、日志、测试或交付物。

## 模型 policy

- `adapter` 必须与 endpoint 一致；`operations` 为非空的 `generate/edit` 子集。
- `models."精确ID"` 是本地白名单，默认 `api_model` 与 ID 相同。group 别名原样发送，由网关处理成员选择；显式 api_model 则使用映射。
- `capabilities` 限制可以发送的参数；`sizes`、`qualities`、`output_formats`、`aspect_ratios`、`image_sizes` 为非空时限制可接受值。
- `max_references`、`max_outputs` 是硬上限；Gemini 的多输出通过多个独立请求实现。
- `options.size_rules` 声明尺寸约束；`transparent_formats` 限制原生透明的编码格式。
- OpenAI 专属 `options`：`generate_path`、`edit_path`、`image_field`、`send_n`、`field_map`、`response_list` 和 `payload`。
- Gemini 专属 `options`：`generate_path`、`generation_config`。只有需要覆盖协议时才配置；固定字段不可用于绕过 capability。

各协议的能力边界与模型配置方法见 [capability-matrix.md](capability-matrix.md)。新增模型必须依据实际 endpoint 协议，而不是按模型名猜测。

## 配置发现

使用随 skill 分发的 `scripts/imggen/agent_config.py`，复制自公共库共享模板，运行时不依赖仓库级 `shared` 目录。

- 显式 `--config` 最高优先；兼容 `IMAGEGEN_CONFIG` 作为显式覆盖。
- 自动发现依次检查当前工作目录、skill 目录、最近 Git 根目录、`~/.agents/agent_config.toml`，命中首个文件即停止。
- 显式路径不存在时直接失败；命中文件缺少生图 section 时也不合并其他文件。需要全局配置时明确传 `--config ~/.agents/agent_config.toml`。

通过 `imggen list` 核对静态配置，再对选中的 endpoint 用 `imggen models` 比较目录。目录可见仅证明认证和模型列表，不代表生成、编辑或某个参数已实测。HTTPS 使用系统信任库；不关闭证书校验。

## 新模型接入与选择

1. 核对实际 API 协议，选择已有 adapter。模型名字不决定协议。
2. 新增精确 policy：operations、capabilities、可接受取值、数量限制；需要本地别名时显式设 api_model。
3. 已有字段能表达时只改配置；固定 payload 不代替缺失的动态参数，也不能用于绕过能力检查。全新协议或动态字段需要实现和测试。
4. 运行 list、dry-run 验证配置；目录查询和本地校验不能替代获授权的真实生图、编辑验收。

未指定模型时，Agent 先检查默认项，再找同 provider 其他已配置模型/endpoint；最终显式传 -p/-e/-m。CLI 不自动 fallback。用户明确指定模型时保持该选择，能力不符则说明问题；跨 provider 前说明原因，不隐式借用凭据。
