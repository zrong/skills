# Caddy

caddy 在远端读取本机管理 API 和 caddy adapt 结果，仅返回站点、签发策略与版本摘要。same_sites 和 same_policies 不等于完整路由相同。单文件挂载要核对容器读到的文件与宿主一致。禁止打印适配结果或管理 JSON。

获批后先保留独立、完整、可用的上版配置，确认 import 也固定到旧文件。`caddy-reload --item /etc/caddy/previous.Caddyfile` 预览校验和回退命令。执行时验证两份配置，热加载后重新比对，失败尝试恢复运行配置。若连接中断，先核对实际运行状态。磁盘文件的恢复与业务验证由调用方完成。
