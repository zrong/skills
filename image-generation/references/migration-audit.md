# System imagegen 迁移审计

源目录只读：`/Users/zrong/.codex/skills/.system/imagegen/`。

## 2026-11-17：恢复公共 skill 的通用边界

provider 和模型完全由配置决定；公共模板覆盖三种协议，既有模型名称不作为支持上限。上一轮将本机 hc-88 配置写进公共说明和模板的做法已纠正，本机真实配置与历史测试结果保留。

## 2026-11-16：选择性同步与 hc-88 收敛

- 当时本机配置与可分发示例仅保留 hc-88，两个入口分别为 OpenAI Images 的 `group/gpt-image`、Gemini 原生协议的 `group/nana-banana`；同 provider 显式引用单份凭据，删除其他生图 provider 配置。
- 使用公共 `agent_config.py` 模板补齐全局配置兜底，保留首个文件命中、不合并的规则；用系统信任库验证 HTTPS。
- 同步提示词扩写边界、输入图角色、位图适用范围、单项迭代、结果验收与项目交付规则，新增中文 prompt 样例；没有切换为 Codex 内置工具默认路由。
- 默认输出改到当前工作目录 `outputs/image-generation/`；透明请求检查实际输出后缀，拒绝 JPEG，并验证返回图具有有效 alpha，避免静默铺白底。
- Gemini policy 增加比例/分辨率白名单，忽略 `thought=true` 的中间图片。
- 四个真实测试均返回有效 1024×1024 PNG：两个组各一次生图、一次蓝灯改橙灯编辑；GPT 两张保留透明通道。网关用量记录显示命中 API易 `gpt-image-2.6-all` 与 `gemini-nano-banana-2.1`，均为 HTTP 200。GPT 编辑主体宽高约放大 6%，并有边缘色溢，不能当成像素级局部修改保证。
- 本次 Python 3.13 语法编译、57 项自动化测试、skill frontmatter 校验与 diff 格式检查通过；下面的 24 项测试和 provider 调用是历史迁移记录，不是当前测试总数。
- 内置 skill 关于 GPT Image 2 不支持透明背景的旧说明没有照搬；原厂与网关组模型能力分别记录。

下表保留最初迁移范围，不能据此认为旧 endpoint 仍在当前配置中。

| 系统能力 | image-generation v26.29.14 |
|---|---|
| `generate` | 统一 `imggen generate`，由 endpoint adapter 执行 |
| `edit`、多 `--image`、`--mask` | `imggen edit`，policy 校验多参考图和 mask |
| `generate-batch` JSONL、并发、fail-fast | 同名命令，固定 endpoint、job 可切 allowlist 内模型 |
| prompt / prompt-file | positional、`--prompt`、`--prompt-file` 三选一 |
| structured augmentation | `prompting.py`，同一组 use-case/scene/subject/style 等字段 |
| size/quality/background/format/compression/moderation/input-fidelity | provider-neutral request + model capability 校验 |
| dry-run | 配置、模型、文件、参数、输出校验后打印脱敏请求，不发网络 |
| 输出命名、防覆盖、out-dir | `output.py`；写入前 preflight，格式与扩展名不一致时转码 |
| downscale | Pillow 保留原图并生成后缀副本 |
| 瞬时错误重试 | 超时、连接错误及指定 408/409/429/5xx 指数退避 |
| GPT Image 2 尺寸规则 | 配置驱动 `size_rules`，不在代码中按模型名猜测 |
| chroma key、auto-key、soft matte、despill、contract、feather | `imggen chroma-key` / `chroma.py` |
| CLI 参数与 prompting 参考 | `references/cli.md`、`prompting.md` |

新增能力：

- OpenAI/Gemini/Seedream 独立 adapter；
- endpoint 独立凭据和 exact model allowlist；
- capability matrix 与参数前置拒绝；
- Gemini 原生 generateContent 多图语义编辑；
- Seedream 生成、编辑、组图、stream、seed、watermark；
- Seedream 5.0 Pro 官方 point/bbox 标注和可恢复 session。

没有复制的宿主专属内容：

- Codex 内建图片工具的路由和网络沙箱说明；
- `agents/openai.yaml` 与 Codex UI 图标资源；
- 系统 skill 的安装位置和内建 tool 调用约定。

这些不是 CLI 功能，且继续由 Codex 系统目录管理。系统 skill 本身未修改。

## 验证记录

- 自动化回归：24 个测试覆盖配置查找优先级、endpoint/model 严格 allowlist、三类 adapter 参数映射、透明输出、批处理防覆盖、交互 session 和 chroma-key。
- 旧/新 CLI 对照：`generate`、`edit`、`generate-batch` 的 dry-run 均保留 prompt augmentation、模型、尺寸、质量、格式和目标路径语义；batch job 的 `out` 始终约束在 `--out-dir` 内。
- APIYi 实际调用：OpenAI、Gemini、Seedream 的生成与编辑均已产出有效图片；Gemini 与 Seedream 的多参考编辑已验证。
- SiliconFlow 实际调用：OpenAI-compatible adapter 已产出有效图片。
- 火山方舟实际调用：`doubao-seedream-5-0-pro-260628` 已完成两轮连续编辑；第二轮 session 明确引用第一轮输出，session 中不含凭据字段。
- 可复用技能评测题位于 `evals/evals.json`，覆盖 OpenAI mask/透明输出、Gemini 多参考语义编辑和 Seedream 5.0 Pro 连续交互。
