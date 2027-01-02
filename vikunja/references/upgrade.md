# Vikunja 升级与恢复

## 1. 只读检查

需要 [server-ops](https://github.com/zrong/skills/tree/main/server-ops) 的 compose_release、uv、Python 3.13+、OpenSSH 和 curl。远端需 Linux 或 NAS、Python 3、Docker Compose。由调用方用 `agent_config.find_skill_scripts` 分别解析 server-ops 和本 Skill 的 scripts 目录为 OPS 和 APP。按 server-ops 的 SKILL.md 将 uv 环境和缓存放在当前工作目录 outputs 下。INV 指向私有 inventory，HOST 是清单主机名，STACK 是该主机 app 根下的单层 Compose 目录名。禁止猜测主机、扫描其他实例或把现场信息写回公共 Skill。

```bash
uv run --project "$OPS" python "$APP/upgrade_check.py" --non-interactive \
  --inventory "$INV" --host "$HOST" --stack "$STACK"
```

可加 `--purpose` 选已登记连接，`--service` 覆盖默认服务名，`--current-only` 跳过 GitHub 查询。命令只核对单个运行容器、Compose 配置、运行镜像的 OCI 版本标签和上游发布页。输出 JSON，退出 0 时 `up_to_date` 表示版本相同，`update_available` 表示有候选，`ahead` 禁止自动降级，`current_only` 未比较。退出 1 查 stage（inventory、instance、upstream），退出 2 查参数。浮动标签看 current，health 为 none 仍需业务验收。版本相同不代表镜像摘要相同。未知版本、配置漂移或多副本先停止核对。

默认服务为 `vikunja`。支持 `vikunja/vikunja` 的正式版本 `X.Y.Z`。对照[发布记录](https://github.com/go-vikunja/vikunja/releases)、[版本策略](https://vikunja.io/docs/versions/)和[镜像标签](https://hub.docker.com/r/vikunja/vikunja/tags)，逐版检查数据库要求、认证会话、配置变化、附件存储与强制中间版本。每一跳分别验证，不能仅凭最新版本号决定跨版本直升。

## 2. 基线与备份

先按[兼容性检查](upgrade-compatibility.md)逐版列出停止条件。涉及 PostgreSQL 迁移时先按[隔离演练](postgresql.md)验证目标和原版本。演练通过后仍需取得正式变更授权，并在正式停写后重新备份。

### 只读业务验收

```bash
uv run --project "$APP" python "$APP/upgrade_verify.py" --non-interactive \
  --target "$VERSION" --week "$WEEK" --attachments

uv run --project "$OPS" python "$APP/upgrade_verify.py" --non-interactive \
  --inventory "$INV" --host "$HOST" --stack "$STACK" --postgres "$PG" \
  --deep --target "$VERSION" --week "$WEEK" --attachments --require-restricted
```

- 第一条仅需已有 API 配置，第二条需 server-ops 的 worker 和 smtp_probe。可通过 `--config` 选择私有配置文件。版本 X.Y.Z 和 ISO 周均可省略。只使用 HTTPS 或本机回环 HTTP，不跟随重定向。原 Token 需有项目和任务读取权限。
- 分页获取可见项目与任务，对照完成筛选，按任务工具的日期规则核对指定周。加 `--attachments` 下载可见任务中列出的附件并计算 SHA-256。普通 API 结果限当前账号可见范围。深度模式另核对数据库所有任务附件和磁盘文件，权限不足时会失败，禁止自动扩权。
- 深度检查限定[受支持的 PostgreSQL 部署](postgresql.md)，核对用户、看板、Token 数、任务关键字段、文件映射、迁移编号、容器重启及本次启动最近 500 行日志中的严重错误特征。只忽略空的 .tmp 目录，未知文件、软链接或缺失文件均停止。加 `--require-restricted` 检查应用角色的五个高权限标志，不代替对象权限审计。可显式追加 `--smtp` 检查[邮件认证](mailer.md)。
- 在同一可见范围和选项下，将首次成功 JSON 作为受保护的基线，后续传 `--baseline FILE` 比对业务数量、内容及附件摘要。基线含数据库时检查原迁移编号仍存在。另用 `--migrations FILE` 精确比较目标编号。正常新写入也会导致差异，需人工核对。没有基线时只核实本次可用性和内部一致性。
- 退出 0 表示本次所选检查通过或演练预览成功，1 按 stage 排查，2 检查参数。禁止将 plan 当作演练通过。失败时不回显异常、配置或业务数据。绝不调用 sync-weekly。

### 正式备份

以下所有操作按本次授权范围执行。只询问版本时到此停止。备份、拉取、停服、变更、测试写入及回滚需明确授权。沿用同一 inventory、host 和 purpose，通过 `Server.from_inventory` 取得连接，在 `node.paths["app"]` 下已核对的 STACK 目录操作。下文 SERVICE 为已核实的 Compose 服务名。变更前复查容器、镜像 ID、挂载、容量及维护窗口。复跑先检查已有恢复点和线上状态，目标版本、摘要和业务验证均一致时跳过。

1. 确认任务 API 指向该实例。通过 `uv run --project "$APP" python "$APP/vikunja_tool.py" --non-interactive list-projects` 和同入口的 `list-tasks --limit 5` 在受控环境核对可见项目和样本任务。记录预期权限与已有附件的只读可用性，不输出业务正文。不要用 `sync-weekly` 测试。
2. 在受保护的备份位置创建本次唯一恢复点，目录 700、文件 600。保留 Compose 原配置、挂载映射、文件属主权限和旧镜像 ID，用唯一回退标签保留旧镜像并核对 ID。凭据沿用既有秘密管理和受控恢复流程，不把含密配置、数据库或业务内容写入仓库、日志或本地报告。
3. 按[官方备份清单](https://vikunja.io/docs/what-to-backup/)定位真实数据库、附件存储、配置和恢复所需密钥。暂停定时同步、外部写入和其他写入者，执行 `docker compose stop "$SERVICE"`，保留独立数据库运行，核实无其他实例写入。
4. PostgreSQL 通过已授权数据库连接对应用库执行一致的 `pg_dump -Fc`，核对 `pg_restore --list`，确认角色、扩展和权限可恢复。在隔离空库试恢复验证。SQLite 需停写后备份完整数据库目录并核对副本完整性。其他后端按其一致性方案核验，未确认就停止。同步保护同一时间点的附件卷或对象版本，核对文件数量、权限和样本摘要。可按[官方 CLI](https://vikunja.io/docs/cli/)补充应用级 dump，勿只备份容器目录。

校验备份摘要并确认可恢复，缺项即停止。若在停服后、启动新版前中断，先确认数据库未变化，获准后恢复原配置并按第 4 节启动旧镜像。

## 3. 切换与验收

核对目标平台的官方版本标签和摘要，将 Compose 中该服务的 image 固定为已批准的精确版本。按已批准方案切换数据库、附件路径及必要配置，其他设置保持不变。直拉不通时可提前用 [server-ops 离线中转](https://github.com/zrong/skills/blob/main/server-ops/references/docker.md) 并跳过下方 pull。以下命令逐步执行，任一步失败即停。

```bash
docker compose config --quiet
docker compose pull "$SERVICE"
# 先核对实际拉取的镜像摘要、架构和 OCI 版本，再执行下一步
docker compose up -d --no-deps --pull never "$SERVICE"
```

重跑第 1 节并比对预期版本和镜像 ID，检查重启次数、健康与迁移错误。只报告脱敏结果。

确认数据库迁移结束且无重复失败，再重复只读基线，核验认证、项目可见性、任务筛选和已授权附件读取。保留原有权限，不自动新建令牌或创建任务。全部通过后才恢复入口和同步。

## 4. 回滚

迁移错误、认证异常、任务缺失或附件不可读时保持停写，保留失败现场。获准后停止新版，核实是否已写库。若迁移已发生或状态未知，禁止直接用旧程序连接新库。保护新增数据并评估损失后，在独立目标恢复升级前数据库及同一时点的附件，验证完整性与权限后切回。恢复旧配置及回退镜像，特别核实原先浮动标签对应的旧 ID。用 `docker compose up -d --no-deps --pull never "$SERVICE"` 启动，重复基线并核对镜像 ID。未经明确授权不覆盖原库、不清理失败副本、不运行逆向迁移。
