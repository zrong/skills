# FileBrowser Quantum 升级与恢复

## 1. 只读检查

需要 [server-ops](https://github.com/zrong/skills/tree/main/server-ops) 的 compose_release、uv、Python 3.13+、OpenSSH 和 curl。远端需 Linux 或 NAS、Python 3、Docker Compose。由调用方用 `agent_config.find_skill_scripts` 分别解析 server-ops 和本 Skill 的 scripts 目录为 OPS 和 APP。按 server-ops 的 SKILL.md 将 uv 环境和缓存放在当前工作目录 outputs 下。INV 指向私有 inventory，HOST 是清单主机名，STACK 是该主机 app 根下的单层 Compose 目录名。禁止猜测主机、扫描其他实例或把现场信息写回公共 Skill。

```bash
uv run --project "$OPS" python "$APP/upgrade_check.py" --non-interactive \
  --inventory "$INV" --host "$HOST" --stack "$STACK"
```

可加 `--purpose` 选已登记连接，`--service` 覆盖默认服务名，`--current-only` 跳过 GitHub 查询。命令只核对单个运行容器、Compose 配置、运行镜像的 OCI 版本标签和上游发布页。输出 JSON，退出 0 时 `up_to_date` 表示版本相同，`update_available` 表示有候选，`ahead` 禁止自动降级，`current_only` 未比较。退出 1 查 stage（inventory、instance、upstream），退出 2 查参数。浮动标签看 current，health 为 none 仍需业务验收。版本相同不代表镜像摘要相同。未知版本、配置漂移或多副本先停止核对。

默认服务为 `filebrowser`。仅支持 Quantum 官方 `gtstef/filebrowser`，稳定版格式为 `X.Y.Z-stable`。对照[上游发布说明](https://github.com/gtsteffaniak/filebrowser/releases)和[镜像标签](https://hub.docker.com/r/gtstef/filebrowser/tags)，逐版检查数据库格式、配置、API Key、source 权限和分块协议。原版 File Browser、自建补丁或不同仓库需要单独评估。

## 2. 基线与备份

以下所有操作按本次授权范围执行。只询问版本时到此停止。备份、拉取、停服、变更、测试写入及回滚需明确授权。沿用同一 inventory、host 和 purpose，通过 `Server.from_inventory` 取得连接，在 `node.paths["app"]` 下已核对的 STACK 目录操作。下文 SERVICE 为已核实的 Compose 服务名。变更前复查容器、镜像 ID、挂载、容量及维护窗口。复跑先检查已有恢复点和线上状态，目标版本、摘要和业务验证均一致时跳过。

1. 核对业务 API 端点确实指向当前实例。选择一个已授权 source 和只读样本，记录下列基线。不要用另一个实例代验。
2. 在受保护的备份位置创建本次唯一恢复点，目录 700、文件 600。保留 Compose 原配置、挂载映射、文件属主权限和旧镜像 ID，用唯一回退标签保留旧镜像并核对 ID。凭据沿用既有秘密管理和受控恢复流程，不把含密配置、数据库或业务内容写入仓库、日志或本地报告。
   - `filebrowser --non-interactive doctor --online --source "$SOURCE" --path "$DIR" --json` 核验可见性、目录和 TLS。
   - `filebrowser --non-interactive checksum --source "$SOURCE" --path "$FILE" --json` 核验内容。若依赖媒体索引，再用 `duration` 记录样本时长。
3. 等待上传、分块合并和后台写入结束，进入维护窗口。定位实际配置、SQLite 主库及 WAL 所在挂载，确认数据持久化。使用 `docker compose stop "$SERVICE"` 后确认无其他写入者，冷备完整数据库目录（含现有 WAL、SHM）、应用设置和权限。在隔离副本检查 SQLite 完整性。元数据备份无法恢复 source 文件，若升级可能改写源文件，另行确认保护方案。

校验备份摘要并确认可恢复，缺项即停止。若在停服后、启动新版前中断，先确认数据库未变化，获准后恢复原配置并按第 4 节启动旧镜像。

## 3. 切换与验收

核对目标平台的官方版本标签和摘要，将 Compose 中该服务的 image 固定为已批准的精确版本，保留其他配置。以下命令逐步执行，任一步失败即停。

```bash
docker compose config --quiet
docker compose pull "$SERVICE"
# 先核对实际拉取的镜像摘要、架构和 OCI 版本，再执行下一步
docker compose up -d --no-deps --pull never "$SERVICE"
```

重跑第 1 节并比对预期版本和镜像 ID，检查重启次数、健康与迁移错误。只报告脱敏结果。

重复基线检查，确认目录授权、代表文件 SHA-256、媒体索引及 TLS 符合预期。索引未完成时报告待确认，禁止用列表大小代替内容校验。上传、覆盖或删除测试需另行授权并使用隔离目录。

## 4. 回滚

启动失败、反复重启、权限扩大、样本异常或认证失败时暂停入口与写入。记录失败阶段并保留现场。获准后停止目标容器，恢复原 Compose 和已核对 ID 的回退镜像。若新版已打开或迁移数据库且无法证明向下兼容，先保全新数据，再一致恢复同一恢复点的配置和数据库目录，禁止混用新旧 WAL。若已有新写入，先确认差异与损失范围。用 `docker compose up -d --no-deps --pull never "$SERVICE"` 启动并核对旧镜像 ID、数据库和业务基线后再开放入口。
