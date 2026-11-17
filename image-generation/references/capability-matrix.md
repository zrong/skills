# 协议能力与模型匹配

模型 ID 与连接由用户配置决定，协议与能力由 Skill 内置入口档案维护。GPT Image 2.6、Nano Banana 2.1、Seedream 是常用配置对象，其他模型只要匹配已实现协议及参数，也可以接入。

| adapter | 协议 | CLI 可表达能力（须 policy 允许） |
| --- | --- | --- |
| openai | Images generations / multipart edits | 多参考图、alpha mask、size、quality、background、output_format、compression、moderation、input_fidelity |
| gemini | generateContent，text + inlineData | 多参考图、aspect_ratio、image_size；提取最终图片，跳过 thought；多输出为多个请求 |
| seedream | Ark Images generations，image 参考图 | 生图和编辑、size、seed、watermark、stream、sequential；支持的版本可配置 interactive_edit 连续坐标编辑 |

## 常用家族的配置方法

- **GPT Image 2.6**：通常匹配 OpenAI Images。quality、编码格式、透明背景、参考图数量和尺寸约束应按实际服务入口声明；官方、代理变体和网关组不必相同。CLI 当前输出 PNG/JPEG/WebP，不能仅增加 policy 就宣称支持 GIF/SVG 或尚未实现的动态参数。
- **Nano Banana 2.1**：通常匹配 Gemini 原生协议；用 aspect_ratios 和 image_sizes 声明该入口接受的比例及分辨率，不发送 OpenAI 的 quality、mask 或 background。配置中的模型 ID 按服务实际名称填写；需要别名时用 profile 绑定能力档案，不自动改写 nana/nano 拼写。兼容层若另有协议，应依据契约选择 adapter。
- **Seedream**：使用 seedream adapter 传图编辑，不等于 OpenAI multipart edits。基础编辑不要求 interactive_edit；只有支持坐标交互的模型才声明该能力并使用 [连续编辑流程](seedream-interactive.md)。不同版本的数量、尺寸及可选字段分别配置。
- **其他模型**：新增内置入口档案并核对能力，或显式绑定已确认兼容的 profile。新名字不是拒绝理由；不兼容协议或未实现参数才需要扩展代码。

档案按具体入口维护限制，不是家族能力保证。capability 表示本地允许发送，并不能证明上游接受。网关组各成员能力也不是并集；fallback 成员可能拒绝参数，不能静默删参来宣称成功。

## 扩展边界与验证

同协议、已有参数范围内的接入新增或绑定内置档案；新动态字段需扩展 ImageRequest、CLI、校验及 adapter。异步提交/轮询、Chat Completions 图片或 Responses 工具调用等协议不在现有三种 adapter 的通用契约内，需另行实现。

原生透明与后处理去背景独立；原生请求检查 PNG/WebP 后缀及实际 alpha，模型还可进一步限制格式。没有原生 background 能力时使用后处理，不把白底或棋盘格当透明。

单元测试验证本地规则和协议编码；真实调用证明特定入口在测试时可用，两者分别报告。一次本机测试的详情见 [hc-88 历史快照](hc88-validation-snapshot.md)，不得将其当成所有 provider 的配置要求。
