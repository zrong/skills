# 清单

复制 [示例](../assets/inventory.example.toml) 到使用方。顶层为 defaults、groups、hosts，主机以 group 引用一个组，必须解析出 connections.default。每个用途都是独立连接，后层同名用途整体替换。平台支持 linux、nas、macos、windows。services 填用于检查的 systemd 单元，mounts 填必需挂载，tags 仅标注。

```toml
[hosts.web]
group = "web"
connections.default = {ssh="web"}
connections.audit = {ssh="reader@web",identity="web"}
caddy = {container="proxy",admin_container=true}
```

可用 `--inventory 文件 --host web --purpose audit status`。容器内管理接口才启用 admin_container，要求容器具备 wget。主机服务可用 `caddy = {sudo=true}`，sudo 仅用于读取存储和运行命令。用 names 指定公开域名列表，缺省从 HTTP 主机匹配器提取。禁止放入任何秘密。
