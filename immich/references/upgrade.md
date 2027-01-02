# Immich 升级与恢复

## 1. 只读检查

需要 [server-ops](https://github.com/zrong/skills/tree/main/server-ops) 的 compose_release、uv、Python 3.13+、OpenSSH 和 curl。远端需 Linux 或 NAS、Python 3、Docker Compose。由调用方用 `agent_config.find_skill_scripts` 分别解析 server-ops 和本 Skill 的 scripts 目录为 OPS 和 APP。按 server-ops 的 SKILL.md 将 uv 环境和缓存放在当前工作目录 outputs 下。INV 指向私有 inventory，HOST 是清单主机名，STACK 是该主机 app 根下的单层 Compose 目录名。禁止猜测主机、扫描其他实例或把现场信息写回公共 Skill。

```bash
uv run --project "$OPS" python "$APP/upgrade_check.py" --non-interactive \
  --inventory "$INV" --host "$HOST" --stack "$STACK"
```

可加 `--purpose` 选已登记连接，`--service` 覆盖默认服务名，`--current-only` 跳过 GitHub 查询。命令只核对主服务和机器学习容器、Compose 配置、运行镜像的 OCI 版本标签和上游发布页。输出 JSON，退出 0 时 `up_to_date` 表示版本相同，`update_available` 表示有候选，`ahead` 禁止自动降级，`current_only` 未比较。退出 1 查 stage（inventory、instance、companion、upstream），退出 2 查参数。浮动标签看 current，health 为 none 仍需业务验收。版本相同不代表镜像摘要相同。未知版本、配置漂移或多副本先停止核对。

默认核对同一项目的 `immich-server` 和 `immich-machine-learning` 两个官方镜像，支持 release、latest 或确定的版本号。companion 为机器学习容器检查结果。两者不一致、使用加速后缀、跨机部署、单独维护或缺失时，停止自动判定并分别核实。PostgreSQL、向量扩展和缓存服务需另查版本。

## 2. 升级评估和备份

以下所有操作按本次授权范围执行。只询问版本时到此停止。备份、拉取、停服、变更、测试写入及回滚需明确授权。沿用同一 inventory、host 和 purpose，通过 `Server.from_inventory` 取得连接，在 `node.paths["app"]` 下已核对的 STACK 目录操作。下列命令以默认服务名为例。变更前复查容器、镜像 ID、挂载、容量及维护窗口。复跑先检查已有恢复点和线上状态，目标版本、摘要和业务验证均一致时跳过。

1. 阅读[官方升级说明](https://docs.immich.app/install/upgrading/)和[每个中间版本的发布记录](https://github.com/immich-app/immich/releases)。对比目标版本附带的 Compose 和环境模板，特别确认跨主版本的中间步骤、移动客户端兼容性、数据库扩展、硬件加速和挂载路径。依赖服务需要变更时单独制定方案并获得授权，不能照搬应用升级命令。
2. 核对 API 与实例归属，记录授权相册、样本原图和外部图库可读性、队列状态及现有错误。不要触发扫描、上传、标签写入或相册同步。
3. 在受保护的备份位置创建本次唯一恢复点，目录 700、文件 600。保留 Compose 原配置、挂载映射、文件属主权限和旧镜像 ID，用唯一回退标签保留旧镜像并核对 ID。凭据沿用既有秘密管理和受控恢复流程，不把含密配置、数据库或业务内容写入仓库、日志或本地报告。分别保留两个旧镜像，核对现有外部图库和存储挂载。
4. 暂停客户端写入并等任务完成，按维护窗口停应用和机器学习服务，保持数据库可读。依照[官方备份与恢复说明](https://docs.immich.app/administration/backup-and-restore/)保护同一时点的 PostgreSQL 导出、上传目录、图库、用户头像及外部原件。数据库备份不含照片和视频。核验文件摘要、原路径、属主及隔离库恢复结果。无法保证恢复时停止。

## 3. 切换和验收

固定两个服务的同一目标版本，使用 IMMICH_VERSION 时仅修改对应变量。先核对最终镜像、平台、摘要和依赖兼容性。仅限无需改动数据库、缓存或网络的升级，逐步运行以下命令。

```bash
docker compose config --quiet
docker compose pull immich-server immich-machine-learning
# 核对两个镜像的版本和摘要后继续
docker compose up -d --no-deps --pull never immich-server immich-machine-learning
```

重跑第 1 节，核对两个运行镜像 ID 及健康、数据库迁移、队列和客户端访问。复核原始样本、相册权限及外部图库路径。全部通过后恢复写入。

## 4. 失败恢复

迁移错误、配套版本不一致、挂载缺失或原件不可读时保持停写，勿触发重新扫描。保留失败数据并核对新增写入。获准后恢复原配置和两个原镜像。迁移状态未知或不兼容时，先在隔离目标恢复同一时间点的数据库、扩展和文件，再切回原路径。用原版本及 `--pull never` 启动，复验基线后再放行。不可直接让旧程序访问已迁移的库。
