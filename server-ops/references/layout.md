# 路径

POSIX 规划默认根 /srv，子目录 app、docker、containerd、data、bak、logs、tmp、www。按命令行 `--path app=/opt/apps`、主机 layout、组 layout、defaults.layout、平台默认依次查找。可在清单用 root 整体调整。Windows 不套用此布局。NAS 必须先检查实际挂载。

info 展示规划值。layout 检查目录存在性，storage 读取磁盘与挂载，docker 核对运行中的 DockerRootDir。containerd 另核对有效 root 和挂载依赖。目录存在不能证明磁盘正确。现有部署优先登记真实路径，禁止据默认值搬迁。
