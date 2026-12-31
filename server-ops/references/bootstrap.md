# Debian 或 Ubuntu 新机

先运行 `--host demo bootstrap check` 查看发行版、NTP、工具、磁盘、监听与现有防火墙。对照云安全组、SSH 救援路径、磁盘 ID、UUID 和备份，明确授权后才能执行单一组件。已有生产主机禁止套初始化流程。目录、Docker 和日志需要已挂载的根目录。没有分区、格式化或放行端口的自动操作。

| 组件 | 前置与复核 |
| --- | --- |
| time | 已有 NTP 实现，核对 synchronized |
| account | `--user 用户 --public-key 公钥文件`，只接受 Ed25519。核准 sudo 组授权和登录策略，保留旧会话验证新连接 |
| dirs | 先查布局，创建缺少的目录，不改变已有目录所有权 |
| docker | 确认系统无数据。写 Docker data-root、containerd root 及挂载前置检查，已有不同配置停止。需系统软件源提供 docker.io 和 containerd |
| tailscale | 需已配置可信软件源，启动守护进程，注册另行授权 |
| caddy | 核实软件源、80/443 空闲及默认站点影响，再安装启动 |
| logs | 为 logs/*.log 安装轮转配置，核对服务重新打开日志的方式 |

预览如 `--host demo bootstrap dirs --dry-run`。执行前保存原设置，逐项验证。失败时停止后续步骤，对照变更和备份人工恢复，禁止自动卸载或清盘。
