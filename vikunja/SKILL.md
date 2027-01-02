---
name: vikunja
description: Vikunja 任务管理、Joplin 周报同步及 Docker Compose 服务端版本检查、只读验收、隔离升级演练、备份与回滚。
---

# Vikunja Skill

读取自托管 Vikunja 的任务、按授权同步周报或维护服务。

## 服务端维护

服务端维护见[升级与恢复](references/upgrade.md)。只读入口为 `scripts/upgrade_check.py`，在独立 server-ops 环境中运行，必须指定私有 inventory、主机和 Compose 子目录。检查版本无需 Joplin 或业务 API 密钥，日常任务命令无需服务器权限。

| 需求 | 入口与权限 |
| --- | --- |
| 版本与跨版本风险 | `upgrade_check.py` 和[兼容性检查](references/upgrade-compatibility.md) |
| 项目、任务、指定周和附件验收 | `upgrade_verify.py` 使用原 API Token。加 `--deep` 才通过 server-ops 和私有 inventory 核对数据库、容器及文件。可按授权检查[邮件认证](references/mailer.md)。 |
| [PostgreSQL 隔离升级与回滚](references/postgresql.md) | `upgrade_rehearse.py` 默认仅计划。得到演练授权才加 `--apply`。生产切换和回滚按手册单独执行。 |

服务端命令均支持 `--non-interactive`。禁止记录敏感配置、业务正文或原始异常。仅本地受保护的 outputs 可保存脱敏验收结果。服务器地址和目录沿用调用方私有 inventory。

## 任务管理前置依赖

- 仅 `sync-weekly` 需要安装 [Joplin Skill](https://github.com/zrong/skills/tree/main/joplin)。通过 `agent_config.find_skill_scripts` 按 JOPLIN_SKILL_DIR、项目注册、同级安装和全局目录查找。
- Vikunja 实例需要可访问
- 在 `agent_config.toml` 中配置 `[vikunja]` section

## 环境配置

在 `agent_config.toml` 中添加：

```toml
[vikunja]
base_url = "https://tasks.example.com/api/v1"
api_key = ""
api_key_env = "VIKUNJA_API_KEY"
```

`api_key` 保存 Vikunja 创建的 API token。直接值非空时优先使用，否则读取
`api_key_env` 指定的环境变量。旧配置 `api_token` / `api_token_env` 应改名为
`api_key` / `api_key_env`；请求使用 `Authorization: Bearer <API key>`。

配置查找顺序为：当前工作目录、skill 目录、当前 Git 项目根目录、
`~/.agents/agent_config.toml`。密钥为空时，联网操作在请求前停止。
可将 [agent_config.example.toml](agent_config.example.toml) 的 section 合并到现有配置。
Joplin 同步通过 joplin skill 读取 `[joplin]` 的 `api_key` / `api_key_env`。

## 命令指南

建议使用 `uv run --project vikunja/scripts vikunja/scripts/vikunja_tool.py --non-interactive <command>` 执行。

### 1. 项目

- **列出项目**: `list-projects`

### 2. 任务

- **列出任务**: `list-tasks [--project ID] [--done] [--week YYYY-Www] [--limit N]`
  - 使用 `--week` 时，任务归属周按有效日期判断：若任务设置了 `end_date`，优先使用 `end_date`；否则使用 `done_at`

### 3. 同步

- **同步到 Joplin**: `sync-weekly [--note "2026-03-14weeks"] [--week "2026-W14"]`
  - 无参数：同步当前周
  - `--note`：从笔记标题解析目标周
  - `--week`：直接指定 ISO 周
  - 写入 daily 小节时按任务有效日期分组：优先 `end_date`，未设置时使用 `done_at`

## 测试流程

1. `uv run --project vikunja/scripts vikunja/scripts/vikunja_tool.py list-projects`
2. `uv run --project vikunja/scripts vikunja/scripts/vikunja_tool.py list-tasks --done --limit 5`
3. 仅在明确授权写入周报时运行 `sync-weekly`，升级验收不执行同步。


离线回归使用 `uv run --project "$APP" python -m unittest discover -s "$APP/tests" -v`，APP 指向本 Skill 的 scripts。使用 server-ops 时为其设置独立的 uv 环境并另跑该 Skill 的测试。正式维护前按升级手册验证适用条件。
