# 可改写的提示词样例

命令中的 `{PROVIDER}`、endpoint 与模型占位符必须替换为配置实际名称；先检查对应能力和取值。
以下为具体配方。按用户要求保留、删减，不把例子中的配色、对象和布局当作默认要求。完整 spec 可存入 `$PWD/outputs/` 下的 prompt 文件并通过 `--prompt-file ... --no-augment` 发送。

## 游戏图标与透明素材

```text
Use case: stylized-concept
Asset type: 游戏背包图标
Primary request: 一辆薄荷绿玩具货车
Style/medium: 3D 玩具渲染，清晰的材质分界
Composition/framing: 前左三分之四视角，整车完整，四周留边
Constraints: 只有一辆车，真实透明背景，无地面、棋盘格、文字、水印或投影
```

执行参数：`-p {PROVIDER} -e {OPENAI_ENDPOINT} -m {GPT_MODEL} --size 1024x1024 --background transparent --output-format png`。透明要求同时放在 API 参数与 prompt 中。

## 封面与排版留白

```text
Use case: illustration-story
Asset type: 文章封面
Primary request: 一辆公路旅行车穿过雨后的荒野
Style/medium: 克制的电影概念图
Composition/framing: 横向全景，按文章现有标题位置保留空白
Constraints: 不生成标题文字，不增加人物，不添加品牌或标志
```

执行参数可用 `-p {PROVIDER} -e {GEMINI_ENDPOINT} -m {NANO_MODEL} --aspect-ratio 21:9 --image-size 2K`。实际标题方位由页面确定，不能擅自指定。

## 多图合成

```text
Use case: compositing
Input images: 图1是待编辑场景；图2是人物身份和服装参考
Primary request: 将图2人物放进图1现有车门旁
Constraints: 保留图1相机、车辆与背景，保留图2面部和服装；匹配人物尺度、地面接触、遮挡与光线，不增加其他人
```

通过 `edit --image scene.png --image character.png` 依次传入；不要交换图片角色。

## 单项修改

```text
Use case: precise-object-edit
Input images: 图1是编辑目标
Primary request: 只将车顶蓝色警示灯改成橙色
Constraints: 保持整车颜色、几何、相机、材质、光线和背景完全一致；保留灯的大小与位置；不增加部件
```

每次迭代重复保持项，另存 `van-edited-v2.png` 等版本名。

## 图片内文字替换

```text
Use case: text-localization
Input images: 图1是待编辑海报
Primary request: 将原英文标题替换为“末日公路”
Text (verbatim): "末日公路"
Constraints: 保留主体、原排版层级、文字位置与留白；必要时调整字号以容纳四字；不增加其他文字
```

生成后逐字检查文字，不能仅凭模型返回成功判断交付完成。
