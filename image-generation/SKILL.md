---
name: image-generation
description: 通过配置的图片 API 生成、编辑位图，支持参考图、多图合成、mask、批量任务和透明背景。支持按配置接入 GPT Image、Nano Banana、Seedream 及兼容已有协议的其他模型。用户要求 AI 生图、游戏素材、封面配图、改图、参考图编辑或去背景时使用；已有 SVG、图标系统或可编辑源文件的小修改优先直接编辑源资产。
allowed-tools: Bash(uv run *), Read, Grep, Glob, Edit
---

# 图片生成与编辑

使用本 skill 的 CLI 完成 API 生图和编辑。连接配置决定服务地址与模型 ID，Skill 内置档案决定协议与能力；远端目录可见不代表本地已授权。

## 路径与运行环境

- `{SKILL_DIR}` 为本文件所在目录，`{SCRIPTS_DIR}` 为其 `scripts/`。
- 使用 Python 3.13+，统一通过 `uv run --project {SCRIPTS_DIR} imggen` 调用。
- 执行前设置 `UV_PROJECT_ENVIRONMENT="$PWD/outputs/tmp/image-generation/venv"`、`UV_CACHE_DIR="$PWD/outputs/tmp/uv-cache"`、`PYTHONPYCACHEPREFIX="$PWD/outputs/tmp/image-generation/pycache"`。
- 最终产物与 prompt 文件放 `$PWD/outputs/`，临时 JSONL、诊断和缓存放 `$PWD/outputs/tmp/`。未指定输出时默认 `outputs/image-generation/generated.png`，基于当前工作目录。
- 所有命令均无交互，可显式加 `--non-interactive`。HTTPS 使用系统信任库验证证书。

## 配置与边界

配置依次查找：当前工作目录、skill 目录、最近 Git 根目录、`~/.agents/agent_config.toml`，命中第一个文件后停止，不合并。`--config PATH` 优先，其次保留 `IMAGEGEN_CONFIG` 显式覆盖。项目配置缺少生图 section 时，显式使用 `--config ~/.agents/agent_config.toml`。

provider、endpoint、默认模型及精确模型 ID 均取自 `agent_config.toml`；模型能力存放于包内 `scripts/imggen/model_profiles.json`，不再写入用户配置。同 provider 可用 `api_key = "@provider"` 显式共用凭据，也可分别配置 endpoint 凭据。结构见 [configuration.md](references/configuration.md)。

| 模型家族（配置示例） | 协议匹配与用途 |
| --- | --- |
| GPT Image 2.6 | `openai`：Images 生图、参考图编辑；mask、透明底等按实际入口 policy 开放 |
| Nano Banana 2.1（也可能配置为 nana-banana 别名） | `gemini`：generateContent、多参考图、比例和分辨率参数 |
| Seedream | `seedream`：Ark Images 生图、参考图编辑；序列输出、坐标交互按能力开放 |
| 其他或未来模型 | 根据实际协议选择 adapter，配置精确 ID 与参数能力，不依据名字猜测 |

以上是协议匹配指引，不是模型白名单。实际 ID、别名、版本与能力以配置及服务文档为准；不要自动修正 `nana/nano` 拼写。兼容网关可能提供不同协议，应以 endpoint 契约为准。见 [capability-matrix.md](references/capability-matrix.md)。

- 每个连接配置 `base_url`、凭据或同 provider 引用，以及默认模型。其他模型用精确绑定声明；adapter 由内置档案确定，只支持 `openai`、`gemini`、`seedream`。
- 显式参数必须被模型 capability 和取值列表支持，否则请求前报错。不能丢弃用户要求或借用其他 provider 凭据。
- 用户未指定模型时，Agent 优先检查默认模型；能力不足可选择同 provider 内已配置、满足需求的模型或其他 endpoint，并说明选择理由。跨 provider 前先说明原因及差异；不得静默替换用户明确指定的模型。
- 这是 Agent 的请求前选择规则，CLI 本身不会自动选模或在失败后切换。调用时用 `-p/-e/-m` 固定选中项；网络错误不能证明应该换模型。多个候选均适用时优先当前 endpoint，仍无法确定时询问用户。
- 不能把 group 别名替换成白名单外的上游 ID，不能把远端目录里的模型自动加入配置。
- `imggen list` 不显示 Key；`imggen models` 仅诊断目录。配置、日志、报告和示例均不回显真实凭据。

## 内置模型档案

先运行 `imggen profiles --non-interactive` 查看档案，再运行 `imggen list` 确认配置允许调用的模型。单入口只需 provider 下的 `base_url`、`api_key/api_key_env`、`default_model`；多个协议分别放入 `endpoints`。网关别名和未知 ID 用可选 `profile` 绑定已核对兼容的档案；已知精确 ID 唯一匹配时省略 profile。请求始终发送配置中的模型 ID，不发送 profile 名。

档案按具体入口区分；`hc88-*-group` 只描述该网关组，`apiyi-*` 只描述对应兼容入口。Seedream 基础示例须按具体版本核对。profile 默认提供 adapter 与 auth；特殊入口可覆盖 auth，不按 URL 或模型名称片段推断。一个 endpoint 内的模型应共用协议，不同协议拆分连接。

其他可选模型只声明 `models."实际ID".profile`，无需复制能力字段；未绑定的模型不自动开放。旧 models 详细 policy 会报迁移错误。迁移前执行 `imggen migrate-config --config PATH --dry-run --non-interactive`，确认能精确匹配后移除 `--dry-run` 写回；无匹配时先向 Skill 添加档案，不丢弃旧参数。迁移保留凭据及其他 section，幂等且不回显密钥。完整结构与扩展规则见 [配置说明](references/configuration.md)。

## 工作流

### 1. 判断素材与操作

先判断最终资产是否需要 AI 位图。既有 SVG、图标库、可编辑设计源的小改动优先沿用原资产；照片、绘画、游戏精灵等位图需求使用生图，避免以 SVG/HTML 占位图代替。

区分用户意图和 CLI 操作：

- 纯文本新建：`generate`。
- 参考图引导的新图、修改原图、多图合成：CLI 都使用 `edit --image` 传图，但 prompt 必须说明究竟是新建还是保留原图进行修改。
- 每张输入图按顺序标注角色：编辑目标、风格参考、构图参考、人物设定或合成素材。编辑前查看所有目标图。
- 不同资产使用独立 prompt 或 `generate-batch` job；`-n` 只表示同一 prompt 的多个变体，并受模型限制。
- 区域编辑使用支持的 `--mask`；mask 是软引导，仍需说明区域与保持项。

### 2. 准备与检查 prompt

详细需求只整理结构，不增加创作要求；模糊需求才补充能改善结果的构图、材质、光线和用途。人物、道具、品牌、配色、剧情和左右布局必须有用户意图或现有画面的依据。

编辑每轮重复关键保持项，写清改变内容、目标位置、输入角色与遮挡关系。图片内文字逐字引用，说明排版与不添加其他文字。

CLI 可用 `--scene/--subject/--style/...` 结构化字段；已有完整 prompt 文件时用 `--prompt-file ... --no-augment`。`Asset type`、`Input images` 是 prompt 内容，不是 CLI 参数。原则见 [prompting.md](references/prompting.md)，游戏素材、封面、合成和编辑示例见 [sample-prompts.md](references/sample-prompts.md)。

### 3. 验证与执行

先读取 `imggen list`。以下大括号为占位符，替换为配置中的名称；参数也须经过对应 policy 校验。`--config` 使用实际选定文件。

```bash
uv run --project {SCRIPTS_DIR} imggen list --config ~/.agents/agent_config.toml
uv run --project {SCRIPTS_DIR} imggen models --config ~/.agents/agent_config.toml -p {PROVIDER} -e {OPENAI_ENDPOINT}
uv run --project {SCRIPTS_DIR} imggen models --config ~/.agents/agent_config.toml -p {PROVIDER} -e {GEMINI_ENDPOINT}

# 先验证；移除 --dry-run 才调用模型
uv run --project {SCRIPTS_DIR} imggen generate \
  --config ~/.agents/agent_config.toml -p {PROVIDER} -e {OPENAI_ENDPOINT} -m {GPT_MODEL} \
  --prompt "夜雨中的末日都市屋顶，电影概念图" --size 1536x1024 \
  --quality medium --output-format png --out "$PWD/outputs/roof.png" --dry-run

# 多参考图编辑；图的顺序对应 prompt 中的角色
uv run --project {SCRIPTS_DIR} imggen edit \
  --config ~/.agents/agent_config.toml -p {PROVIDER} -e {GEMINI_ENDPOINT} -m {NANO_MODEL} \
  --image ./scene.png --image ./character-sheet.png \
  --prompt "图1是待编辑场景，图2是人物设定。将图2人物放入图1，保留人物身份和图1相机位置" \
  --aspect-ratio 16:9 --image-size 2K --out "$PWD/outputs/composite.png"

# 原生透明底：仅用于配置支持 background 和 PNG 的模型
uv run --project {SCRIPTS_DIR} imggen generate \
  --config ~/.agents/agent_config.toml -p {PROVIDER} -e {OPENAI_ENDPOINT} -m {GPT_MODEL} \
  --prompt "一个薄荷绿玩具货车图标，主体独立，保留真实透明通道，无地面、棋盘格或投影" \
  --background transparent --output-format png --size 1024x1024 \
  --out "$PWD/outputs/van.png"

# Seedream 基础参考图编辑；坐标会话另见扩展章节
uv run --project {SCRIPTS_DIR} imggen edit \
  --config ~/.agents/agent_config.toml -p {PROVIDER} -e {SEEDREAM_ENDPOINT} -m {SEEDREAM_MODEL} \
  --image ./scene.png --prompt "保持构图和主体，只把天空改为晚霞" \
  --out "$PWD/outputs/seedream-edit.png"
```

输出已存在时拒绝覆盖；用户明确要求覆盖才加 `--force`，否则另存版本名。`--downscale-max-dim` 额外生成 `-small` 副本。完整参数、批处理与重试见 [cli.md](references/cli.md)。dry-run 不联网、不写图片，也不能证明上游真实能力可用。

GPT Image 的 quality、格式和参考图上限随服务入口而变，不能把原厂、代理或组成员能力混用。Gemini 使用 `--aspect-ratio` / `--image-size`，Seedream 使用其已声明参数；均按配置校验，不能用 OpenAI 参数冒充。

### 4. 透明背景与后处理

原生透明与后处理是两条路径。支持原生透明时直接请求；不支持时可调用：

```bash
uv run --project {SCRIPTS_DIR} imggen remove-background \
  --input ./generated.png --out "$PWD/outputs/transparent.png" \
  --config ~/.agents/agent_config.toml
```

`remove-background` 先探测独立 matting skill 的配置与实时能力；不可用时记录 `fallback_reason` 并回退 chroma-key。探测成功后的提交、轮询或下载失败直接报错，不静默回退。复杂发丝、玻璃、烟雾先看原图，读取已安装 matting skill 的指令再选择算法。纯色关键色调整可直接用 `chroma-key`。

原生透明请求在调用前检查输出后缀，PNG/WebP 之外的路径会报错；模型 policy 还可进一步限制格式。返回图必须同时有可见主体和实际透明像素，否则不保存为合格产物。白色或棋盘格画面不能代替 alpha。

### 5. 验收、迭代与交付

查看实际产物，检查主体、风格、构图、文字拼写、身份、保持项和禁用元素；透明图还要检查 alpha、白边和阴影。尺寸与模型响应不符时如实说明，不把缩放冒充原生分辨率。

每轮集中修改一个问题，重复关键保持项并另存；持续偏离时重新检查输入角色和 prompt。批量交付逐项检查，每个最终资产都保存到工作区。项目引用的图片不能只留在宿主工具缓存，按用户用途更新消费路径。

交付最终图片、绝对路径、最终 prompt 或 prompt 文件、provider/endpoint/模型别名、关键参数与验收结果。区分本地校验、目录可见和真实生成测试；group 的实际命中后端只有取得路由证据时才报告。

## 扩展与维护验证

已配置 Seedream endpoint 时可直接生图和参考图编辑；只有模型声明 `interactive_edit` 才使用坐标连续编辑，按 [seedream-interactive.md](references/seedream-interactive.md) 使用。技术模块见 [reference.md](reference.md)。

同协议且参数已能表达的新模型，新增 Skill 内置档案或显式绑定已确认兼容的 profile；新增动态参数需扩展 CLI、请求结构与 adapter，不同协议需扩展 adapter。不要因模型名称不熟悉而拒绝已配置且匹配协议的模型，也不要承诺仅填 ID 就能支持任意 API。

修改代码后，以 Python 3.13+ 执行编译与回归，测试临时目录位于当前工作区：

```bash
mkdir -p "$PWD/outputs/tmp/image-generation"
uv run --project {SCRIPTS_DIR} --group dev python -m compileall -q {SCRIPTS_DIR}/imggen
uv run --project {SCRIPTS_DIR} --group dev python -m pytest {SCRIPTS_DIR}/tests -q \
  --basetemp "$PWD/outputs/tmp/image-generation/pytest-tmp" \
  -o cache_dir="$PWD/outputs/tmp/image-generation/pytest-cache"
```
