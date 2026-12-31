# Docker 与系统服务

docker 检查服务端版本、数据根、容器状态与 Compose 项目。images 检查本地镜像标识。services 查看失败单元和运行容器。`logs --item 单元名` 仅取 journal 元数据，不返回消息。`service --item 单元名 --action status` 查询 systemd，指定 `--compose /绝对目录` 查询 Compose。变更可用 start、stop、restart，systemd 还支持 reload。事先核对项目、挂载、镜像、回退版本和流量。执行后重新检查进程与业务健康。
