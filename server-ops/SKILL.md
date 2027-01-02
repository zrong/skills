---
name: server-ops
description: 跨项目服务器运维和 Python server_core 公共库。用于 Linux、NAS、Windows 主机清单、SSH 跳板与传输、Tailscale、目录布局、磁盘、Docker Compose、离线镜像中转、SMTP 认证检查、systemd、Caddy、TLS 签发续期检查、批量文件 SHA-256、备份校验、健康采样及 Debian 和 Ubuntu 新机初始化。具体机器和应用流程由使用方维护。
---

# 服务器运维

一次性只读探测用 SSH 别名。已有清单时使用调用方的 inventory.toml。先确定主机、用途、预期影响和授权，再按需读下表。遇到身份不符、检查失败、凭据缺失或未确认写入就停止。不得自动降级 SSH 校验或切换高权限账号。

## 开始

从当前任务目录执行。安装后把 S 指向实际脚本目录。需要 uv、Python 3.13+ 和 OpenSSH。普通查询不读取服务凭据。

```bash
S="$HOME/.agents/skills/server-ops/scripts"
export UV_PROJECT_ENVIRONMENT="$PWD/outputs/tmp/server-ops/venv"
export UV_CACHE_DIR="$PWD/outputs/tmp/uv-cache"
export PYTHONPYCACHEPREFIX="$PWD/outputs/tmp/server-ops/pycache"
export TMPDIR="$PWD/outputs/tmp/server-ops/tmp"
mkdir -p "$UV_PROJECT_ENVIRONMENT" "$UV_CACHE_DIR" "$PYTHONPYCACHEPREFIX" "$TMPDIR"
uv run --project "$S" server-ops --inventory "$S/../assets/inventory.example.toml" host list --non-interactive
uv run --project "$S" server-ops --ssh demo storage status --non-interactive --json
```

第二条命令需要已核实的 SSH 别名。`--host` 单选，`--group` 筛选，默认并发只读检查。`--json` 输出紧凑 JSON。检查逐机报告，退出 0 表示操作完成，1 表示至少一项失败，2 表示参数或清单错误。泛用状态采样成功仅说明命令可用。对未声明或平台不支持的能力单独记录，不能当作健康。

| 任务 | 参考 |
| --- | --- |
| 配置和身份 | [清单](references/inventory.md)、[访问](references/access.md)、[路径](references/layout.md) |
| 调用与传输（含 Windows 脚本标准输入） | [CLI](references/cli.md)、[SDK](references/sdk.md)、[传输](references/transport.md) |
| 系统与网络 | [新机](references/bootstrap.md)、[Tailscale](references/tailscale.md)、[Docker 和服务](references/docker.md) |
| 入口与告警 | [Caddy](references/caddy.md)、[证书](references/certificates.md)、[监控](references/monitoring.md) |

## Compose 版本检查

独立服务 Skill 可调用 [compose_release.check_cli](references/docker.md) 在本项目的 uv 环境中只读比较运行镜像和上游稳定版。按调用方 inventory 和 app 目录选择单个实例。服务特有的版本策略、备份、升级和恢复由调用方维护。

按[离线镜像中转](references/docker.md)预览并按授权导入精确镜像。跨服务的可信远端模块和只认证不发信的 SMTP 检查见 [SDK](references/sdk.md)。只允许调用方提供固定的可信代码，不执行外部输入。

## 受限目录批量核验

Linux 和 Linux NAS 使用 [SDK](references/sdk.md) 的 inspect_files。只接受可信适配器指定的实际挂载、目录根和相对文件名，不自动跟随链接或跨子挂载。空列表检查挂载和剩余空间。可选 duration=True 对 MP4 经已打开的文件描述符使用 ffprobe 测时。失败项不得作为内容一致的证据。

## 验证与限制

使用 `uv run --project "$S" python -m unittest discover -s "$S/tests" -v`。远端根据任务需要 POSIX sh、Python 3.8+、openssl、Docker、systemd 或 Windows PowerShell。默认预览所有变更，写入须有明确授权、单一目标和回退方案。禁止把配置正文、私钥、密码、Authorization、原始业务日志或环境变量写入报告。传输和执行 SDK 的原始字节仅供可信适配器处理。
