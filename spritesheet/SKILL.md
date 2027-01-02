---
name: spritesheet
description: 从视频精确抽帧、按 PTS 清单处理序列帧，单图或目录本地色键抠图、透明裁剪、制作精灵图和循环动画。支持绿幕、蓝幕、白幕和黑幕以及已有 alpha。适用于 spritesheet、sprite sheet、透明 PNG 与逐帧动画制作。
---

# Spritesheet Generator

从视频中提取帧，去背景、对齐、输出透明 PNG 和 spritesheet 动画图，并生成可交互的播放器用于验证效果。

## 使用场景

- 用户需要从视频中提取动画帧制作 spritesheet
- 用户需要生成游戏用的精灵图（sprite animation）
- 用户需要制作循环动画并验证效果
- 用户有绿幕/蓝幕/白幕视频，需要抠图提取主体

> 详细抠图与裁剪流程（每步输入/输出、算子参数、设计意图）见 [references/pipeline.md](references/pipeline.md)。

## 精确模式与独立抠图

用户明确要求本地色键或已选本地处理时直接执行。仅要求抠图时先保留已有透明度，优先用满足原像素和几何要求的宿主能力，其次由官方 `sorb` Skill 使用已授权的内置服务，最后选本地色键。未授权联网时跳过在线服务。

脚本路径按当前 Skill 发现。需要保留已确认的帧号、颜色、时序或锚点时使用精确模式。它读取第一条视频流，按原画布解码，关闭自动旋转、找循环、居中、缩放和色调归一化。只处理明确选定的本机路径，不调用外部服务。若需其他算法，由上游在提交前选择，不能把色键结果称为模型精修。

```sh
export UV_PROJECT_ENVIRONMENT="$PWD/outputs/.venv/spritesheet"
export PYTHONDONTWRITEBYTECODE=1
run_spritesheet() {
  uv run --project "{SCRIPTS_DIR}" python "{SCRIPTS_DIR}/spritesheet.py" "$@" --non-interactive
}
run_spritesheet extract --input outputs/request.json --bg-color none --output outputs/raw
run_spritesheet matte --input outputs/raw/frames.json --bg-color green --crop --output outputs/keyed
run_spritesheet matte --input part.png --bg-color blue --output outputs/part
```

`extract` 需要 FFmpeg，也可直接传幕色和 `--crop` 一步完成。请求是 `frame-request/1`。以下为格式示意，替换原片路径、指纹和真实帧信息。路径相对请求文件解析。每个不同原片仅列一次，帧号从零开始，帧号和原始整数 PTS 均须严格递增。核对实际解码时间基准与每个 PTS，包含非零首帧及变帧率。

```json
{"format":"frame-request/1","sources":[{"path":"source.mp4","sha256":"原片的 SHA-256","time_base":"1/10240","frames":[{"source_frame_index":2,"pts":22528}]}]}
```

`matte` 可读未裁剪原帧清单、单图或同尺寸 PNG 目录（文件名排序）。输入须为 8 位 RGB 或 RGBA。显式使用 green、blue、black、white 或 alpha。alpha 保留已有透明度，幕色需与主体可分离。绿幕包含去溢色处理，检查发丝、半透明、高光和主体内部。全透明或无透明时会拒绝输出。

`frames.json` 记录 `frames/1`、原画布、整批统一裁剪框、处理方法和各 PNG 的相对路径、摘要、源指纹、源帧号，视频另带 PTS 和时间基准。默认保留全画布，`--crop` 只剪除所有帧都透明的边缘。输出须在调用方 outputs 下。相同结果可重跑，不覆盖不同或受损的目录。

## 快捷模式

从单视频自动找循环、等距采样、抠图、归一颜色并拼图。无需保留精确原帧映射时使用。通过上方 `run_spritesheet --video <视频路径> [选项]` 调用。

### 参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--video` | (必填*) | 视频文件路径（*`--repack-dir` 模式可不填） |
| `--frames` | `8` | 提取帧数 |
| `--cols` | `4` | spritesheet 列数 |
| `--bg-color` | `auto` | 背景色: `auto` / `green` / `blue` / `white` / `black` |
| `--loop-start` | `None` | 手动指定循环起始帧（最高优先级，需与 `--loop-end` 同时给） |
| `--loop-end` | `None` | 手动指定循环结束帧 |
| `--from-frame-zero` | 关闭 | 强制循环包含第 0 帧（旧 CV 帧差法，回退用） |
| `--output-dir` | 工作目录 outputs/spritesheet 下 | 输出目录；未指定时自动创建 `[视频名]-[w]x[h]-[N]f` |
| `--analyze` | 关闭 | 诊断模式：输出 `.analysis.json`，不生成 spritesheet |
| `--txt` | 关闭 | 配合 `--analyze` 打印 ASCII 摘要 |
| `--repack-dir` | `None` | 重打包模式：指定已有输出目录重新组合帧（与视频管线互斥） |
| `--drop-frames` | `None` | 重打包删除帧（1-based，如 `15,16` 或 `15-16`） |
| `--keep-frames` | `None` | 重打包保留帧（1-based，如 `1-14`；与 `--drop-frames` 互斥） |

**循环检测优先级**（正常管线内）：`--loop-start/--loop-end`（手动）> `--from-frame-zero` > **主体感知全局接缝检测（默认）**。默认算法在主体 mask 内全局搜索最优循环接缝，突破旧法两个局限：① 不假设循环从第 0 帧开始（能处理行走等"首帧是静态空闲态"的动画）；② MSE 只在主体区域计算（避免背景稀释造成的误差）。自动结果不可靠时，用 `--analyze` 查看周期候选与质心/大小趋势，再手动指定 `--loop-start/--loop-end`。

### 示例

```bash
# 基本用法（自动检测背景色）
run_spritesheet --video video.mp4

# 指定绿幕背景，16 帧
run_spritesheet --video video.mp4 --bg-color green --frames 16

# 自动检测不可靠时：先诊断，再手动指定区间
run_spritesheet --video video.mp4 --analyze --txt
run_spritesheet --video video.mp4 --loop-start 0 --loop-end 30

# 基于已生成的帧删帧重拼（不重跑抠图）
run_spritesheet --repack-dir ./xxx-420x420-16f --drop-frames 15,16
```

4. **展示结果**：告知用户输出目录，并建议打开 `player.html` 验证动画效果。

## 输出

- `frames/frame_01.png` ~ `frames/frame_NN.png` — 裁切后的独立透明 PNG（每帧）
- `spritesheet.png` — 合并的 spritesheet
- `metadata.json` — 播放元数据（裁切框、循环区间、视频源）
- `player.html` — 可交互的动画播放器（浏览器直接打开）
- `outputs/spritesheet/<视频名>.analysis.json` — 仅 `--analyze` 模式生成，循环分析报告（MSE 曲线、周期候选、质心轨迹、主体大小趋势）

## 注意事项

- 需要大模型辅助判断循环区间时，使用 video-analyzer（见其 `references/loop-analysis.md`），再用 `--loop-start/--loop-end` 应用
- 背景色建议使用**绿幕**效果最佳（Chroma Key 色相分割精度最高）
- 白幕和黑幕因与主体暗部/高光重叠，边缘可能不如绿幕干净
- 默认循环检测已从"CV 帧差法"升级为"主体感知全局接缝检测"（`metadata.loop.method` 由 `cv` 变为 `global`）；主体分离失败（mask 占比过低）时会自动回退全画面法并提示

## 视频生成建议

生成视频时在 prompt 中指定纯色背景，推荐绿幕：

> `pure chroma green background #00FF00, no gradient, no shadows, uniform lighting`

| 背景色 | 色值 | prompt 示例 | 抠图效果 |
|--------|------|-------------|---------|
| 🟢 绿幕（推荐） | `#00FF00` | `pure chroma green background #00FF00` | ✅ 最佳 |
| 🔵 蓝幕 | `#0000FF` | `pure chroma blue background #0000FF` | ✅ 好，蓝色主体冲突时改用绿幕 |
| ⚪ 白幕 | `#FFFFFF` | `pure white background #FFFFFF` | ⚠️ 高光区易混淆 |
| ⚫ 黑幕 | `#000000` | `pure black background #000000` | ⚠️ 暗部易丢失 |
