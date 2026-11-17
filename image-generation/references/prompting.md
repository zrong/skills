# Prompt 组织与迭代

## 扩写边界

详细需求只规范表达和结构，保留用户已给定的细节。模糊需求才补充有用的构图、用途、光线与材质。人物、物件、品牌、配色、剧情、左右布局需要有用户或现有画面的依据。样例是具体创作配方，不代表每次都应添加同等数量的细节。

## 结构与输入角色

可用以下短标签，仅填与本次有关的项：

```text
Use case: stylized-concept / product-mockup / compositing / precise-object-edit 等
Asset type: 最终用途
Primary request: 用户的主要需求
Input images: 图1的角色；图2的角色
Scene/backdrop: 场景
Subject: 主体与动作
Style/medium: 材质与风格
Composition/framing: 相机、构图与留白
Lighting/mood: 光线
Text (verbatim): "准确文字"
Constraints: 必须保留的内容
Avoid: 避免的元素
```

`Scene/backdrop` 指画面场景，`--background` 是 API 的透明输出参数，两者独立。`Asset type`、`Input images` 仅是 prompt 标签，无对应 CLI 开关。

CLI 默认 augmentation 的字段为 `--use-case`、`--scene`、`--subject`、`--style`、`--composition`、`--lighting`、`--palette`、`--materials`、`--text`、`--constraints`、`--negative`。它只组织已有字段，不自行创造画面内容。现有 `--scene` 输出标签兼容旧版 `Scene/background`。

完整自写 spec 使用 `--prompt-file ... --no-augment`，避免重复包裹。prompt 文件、positional prompt 与 `--prompt` 三选一。

## 生成与编辑

用户提供图片可能只为风格、构图、身份或氛围参考。先判断是参考新建，还是对原图的局部修改。CLI 两种情况均用 `edit --image` 传入图像，prompt 中说明意图。

每张图按稳定索引指定角色，例如“图1是编辑目标，图2只用于人物身份，图3只参考画风”。合成时写清主体从哪里移到哪里，如何匹配比例、透视、光线和遮挡。

编辑写清：改变什么、在哪里改变、哪些内容不变。每轮重复关键身份、姿态、服装、相机与背景约束；一次集中调整一个问题。局部 mask 是模型引导，不能承诺像素级不动。

## 用途提示

- 照片：用可观察的镜头、光线、皮肤或织物纹理；写实需求直接说明写实。
- 游戏素材：说明视角、完整轮廓、留边、透视和最终像素用途；贴图说明是否需要无缝。
- 封面：按实际排版说明留白；左右位置由页面或用户确定。
- 图片内文字：逐字引用，说明字体气质、字号关系和位置，不增加其他文字；生成后检查拼写。
- 图表和教育图：先确定真实数据、标签与关系，逐项核验，不以视觉美观代替准确性。

## 透明图

支持原生透明时请求真正 alpha，排除棋盘格、纯色背景和无关阴影。编辑已有透明图时重复“保留透明背景”。不支持原生透明时使用独立去背景流程；需要 chroma-key 时生成阶段选择与主体颜色区分明显的均匀底色。

验收检查：实际 alpha、有可见主体、边缘完整、无白边/色溢；仅有 RGBA 通道但 alpha 全 255 仍是不透明图片。
