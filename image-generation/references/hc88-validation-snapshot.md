# hc-88 历史验证快照

此页仅记录 2026-11-16 本机配置与验证事实，不定义通用 skill 的支持范围。

## hc-88 双模型配置（2026-11-16）

这是本次读取的组配置与 provider 文档形成的调用 policy，不保证未来组成员不变。实际模型白名单以所选配置文件为准。

| 项目 | `group/gpt-image` | `group/nana-banana` |
| --- | --- | --- |
| endpoint / adapter | `openai` / OpenAI Images | `gemini` / Gemini generateContent |
| 当前首选成员 | API易 `gpt-image-2.6-all` | API易 `gemini-nano-banana-2.1` |
| 生图与编辑 | generations / multipart edits | text + inlineData，text 在前 |
| 本地参考图上限 | 2 | 14 |
| 每次命令输出上限 | 1，省略请求 `n` | 10，按数量发独立请求 |
| 尺寸控制 | `size=auto` 或通过 size_rules 的宽高 | `imageSize=1K/2K/4K`，不含 512 |
| quality | `auto/medium/high` | 不发送 OpenAI quality |
| 参考图保真 | 不发送 input_fidelity | 按角色和自然语言约束 |
| mask | 可发送，但属于软引导 | 不发送 |
| 透明背景 | `background=transparent`，仅 PNG | 无 background 参数；用后处理 |
| 请求输出格式 | PNG/JPEG；透明仅 PNG | 协议返回图片，CLI 按目标路径保存 |
| 超时 | 600 秒 | 600 秒 |

Nano Banana 2.1 的宽高比白名单：`1:1`、`1:4`、`4:1`、`1:8`、`8:1`、`2:3`、`3:2`、`3:4`、`4:3`、`4:5`、`5:4`、`9:16`、`16:9`、`21:9`。输出仅提取最终图片，跳过 `thought=true` 的中间思考图。

GPT 尺寸约束保持可与官方原生通道共用的集合：宽高均为 16 的倍数、最长边不超过 3840、长短边比不超过 3:1、总像素 655360–8294400。常用 `1024x1024`、`1536x1024`、`1024x1536`、`2048x2048`、`3840x2160`。4K 在 `-all` 通道可能由超分产生，不能宣称是原生 4K。

## 组与原厂模型的区别

GPT 组当前还有 2.5 all/vip 与 OpenAI 2.6 sunburst 备用候选；Nano 组还有 Nano Banana 2/Pro。组不会把每个成员的参数能力变成并集。当前 policy 主要按首选成员配置，并收窄数量和格式；备用候选遇到不支持参数时仍可能报错，CLI 不会静默删除参数。

因此当前不开放原厂 2.6 的 `xhigh/max`、WebP、GIF/SVG、`complexity` 和 `markup`；也不把原厂的 16 张参考图上限直接套到 `-all`。这些能力以后需要用户选择支持的入口并实测后再增加。`-all` 支持透明 PNG，但公开文档提示 4K 透明不稳定；透明资产先用 1K/2K 并验收 alpha。

API易的 `-all` 与官方 2.6 不等价；Nano Banana 2.1 的 Gemini 参数不能用 OpenAI quality/size 冒充。远端组路由与客户端 provider 切换也是两层行为，客户端始终发送授权的 group ID。

## 保留的通用 adapter

| adapter | 可表达的协议能力 |
| --- | --- |
| OpenAI | generations、edits、多参考图、alpha mask、size/quality/background/format/compression/moderation/input_fidelity；均需 policy 授权 |
| Gemini | generateContent、inlineData、多参考图、aspectRatio、imageSize；不会映射未声明的 OpenAI 参数 |
| Seedream | Ark generations、image、seed、watermark、stream、sequential、5.0 Pro 坐标交互；当前 hc-88 配置未启用 |

原生透明与后处理去背景独立。原生透明请求校验最终后缀和返回图有效 alpha；后处理通过 matting 或 chroma-key 完成，不把白底或棋盘格当透明。

## 来源与验证口径

- hc-88 现网只读组成员和认证目录：2026-11-16 核对。
- [API易 GPT-Image-2.6 官转与 all 差异](https://docs.apiyi.com/api-capabilities/gpt-image-2/vs-gpt-image-2-6-all)：首选模型的取值边界，不是官方 2.6 全能力。
- [API易 Nano Banana 2.1](https://docs.apiyi.com/api-capabilities/gemini-nano-banana-2.1/overview)：1K/2K/4K 和 14 种比例；本次使用同日下载到工作区的文档快照核对，网页抓取未成功。
- [OpenAI Image generation](https://developers.openai.com/api/docs/guides/image-generation)：原厂参数参考，不等于组内每个候选都支持。

单元测试证明本地拒绝与编码规则，真实生图和编辑测试单独记录，不将 mock 测试写成生产验证。
