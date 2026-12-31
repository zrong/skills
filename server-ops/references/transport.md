# 传输

`upload --item 本地文件 --remote 绝对文件` 和 `download --remote 绝对文件 --item outputs/文件` 在 Linux 或 NAS 使用 SHA-256，写临时文件再原子替换。仅用于可放入内存的非敏感普通文件，上传创建权限 600。先核对父目录、挂载和权限。禁止把凭据作为传输样本。

目录使用 `sync --item 本地目录/ --remote /srv/tmp/release/`。预览调用 rsync --dry-run，递归校验内容，限制越界软链，不删除目标额外项。上传后再预览，变化列表应为空。SDK 的 rsync 支持 upload=False。不要用生产目录试跑写入。
