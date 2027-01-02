# Jellyfin 升级与恢复

## 1. 只读检查

需要 [server-ops](https://github.com/zrong/skills/tree/main/server-ops) 的 compose_release、uv、Python 3.13+、OpenSSH 和 curl。远端需 Linux 或 NAS、Python 3、Docker Compose。由调用方用 `agent_config.find_skill_scripts` 分别解析 server-ops 和本 Skill 的 scripts 目录为 OPS 和 APP。按 server-ops 的 SKILL.md 将 uv 环境和缓存放在当前工作目录 outputs 下。INV 指向私有 inventory，HOST 是清单主机名，STACK 是该主机 app 根下的单层 Compose 目录名。禁止猜测主机、扫描其他实例或把现场信息写回公共 Skill。

```bash
uv run --project "$OPS" python "$APP/upgrade_check.py" --non-interactive \
  --inventory "$INV" --host "$HOST" --stack "$STACK"
```

可加 `--purpose` 选已登记连接，`--service` 覆盖默认服务名，`--current-only` 跳过 GitHub 查询。命令只核对单个运行容器、Compose 配置、运行镜像的 OCI 版本标签和上游发布页。输出 JSON，退出 0 时 `up_to_date` 表示版本相同，`update_available` 表示有候选，`ahead` 禁止自动降级，`current_only` 未比较。退出 1 查 stage（inventory、instance、upstream），退出 2 查参数。浮动标签看 current，health 为 none 仍需业务验收。版本相同不代表镜像摘要相同。未知版本、配置漂移或多副本先停止核对。

默认服务为 `jellyfin`，支持官方 `jellyfin/jellyfin` 的 latest 和确定版本标签。两段版本号按末段为零进行数值比较。第三方封装、构建后缀及自定义镜像须按发布方单独核查。

## 2. 升级评估和备份

以下所有操作按本次授权范围执行。只询问版本时到此停止。备份、拉取、停服、变更、测试写入及回滚需明确授权。沿用同一 inventory、host 和 purpose，通过 `Server.from_inventory` 取得连接，在 `node.paths["app"]` 下已核对的 STACK 目录操作。下文 SERVICE 为已核实的 Compose 服务名。变更前复查容器、镜像 ID、挂载、容量及维护窗口。复跑先检查已有恢复点和线上状态，目标版本、摘要和业务验证均一致时跳过。

1. 对照[发行记录](https://github.com/jellyfin/jellyfin/releases)确认数据库迁移、必经版本、插件兼容、客户端要求、硬件转码设备与驱动支持。检查正在播放的会话、录制和后台扫描，避开活跃窗口。核对 API 归属并记录库、示例条目、合集、权限与播放进度基线，不刷新媒体库。
2. 在受保护的备份位置创建本次唯一恢复点，目录 700、文件 600。保留 Compose 原配置、挂载映射、文件属主权限和旧镜像 ID，用唯一回退标签保留旧镜像并核对 ID。凭据沿用既有秘密管理和受控恢复流程，不把含密配置、数据库或业务内容写入仓库、日志或本地报告。核对持久配置、缓存和媒体挂载，确认容器用户、设备映射和媒体目录读写权限。
3. 按[官方备份与恢复说明](https://jellyfin.org/docs/general/administration/backup-and-restore/)执行。使用冷备时先 `docker compose stop "$SERVICE"`，确认进程退出，再完整保护持久配置与数据目录、数据库及日志旁文件、插件、元数据和自定义字幕。外置目录和原媒体文件另行保护，不能由配置备份还原。核对摘要和隔离恢复结果，恢复条件不足时停止。

## 3. 切换与验收

核对目标平台的官方版本标签和摘要，将 Compose 中该服务的 image 固定为已批准的精确版本，保留其他配置。以下命令逐步执行，任一步失败即停。

```bash
docker compose config --quiet
docker compose pull "$SERVICE"
# 先核对实际拉取的镜像摘要、架构和 OCI 版本，再执行下一步
docker compose up -d --no-deps --pull never "$SERVICE"
```

重跑第 1 节并比对预期版本和镜像 ID，检查重启次数、健康与迁移错误。只报告脱敏结果。

核验管理界面、插件加载、原媒体路径、授权库、合集、用户权限和进度。播放测试可能写历史，只有获准后才用指定样本检查直放、字幕和硬件转码。验收不执行全库刷新、批量重命名或元数据重写。

## 4. 回滚

发现迁移失败、循环重启、权限异常、媒体离线或关键插件不兼容时保持停写。保留失败副本，核实新增播放记录等变更。获准后停止新版，恢复旧 Compose 和原镜像 ID 对应的标签。若新版打开过数据库，默认按同一时间点完整恢复持久配置、插件和数据目录，禁止混用新旧数据库文件。确认挂载和属主后用 `docker compose up -d --no-deps --pull never "$SERVICE"` 启动，复验基线后再开放。
