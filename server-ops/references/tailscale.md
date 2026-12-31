# Tailscale

依次查看 `tailscale status`、`tailscale peers`、`tailscale dns`、`tailscale routes`。用 `tailscale ping --item 节点名` 与 `tailscale netcheck` 判断直连、中继、UDP 和 NAT。再对比系统解析、路由选择和 SSH 的实际目标。tailscale_container 可指定容器名。

`tailscale-config --item accept-dns` 等默认预览。可选 up、accept-dns、reject-dns、accept-routes、reject-routes。先核实管理通道不依赖即将修改的路径，记录旧值和回退方式。up 只面向已登记的节点，不传注册密钥或打印认证链接。需要重新认证时由所有者完成。
