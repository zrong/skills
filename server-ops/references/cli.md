# CLI

以下均接在 server-ops 后。清单可选，缺省读取当前目录 inventory.toml。直接模式使用 `--ssh alias --platform linux`。主机读操作有 list、info、ssh-check、status、check、storage、layout、network、monitor、docker、images、services、tailscale、caddy、issuers、certs。单独用 `tcp example.org --port 443`、`http example.org` 和 `tls example.org` 从操作机探测。http 默认 HTTPS，只返回状态码，不跟随跳转。

写入默认预览，可显式给 `--dry-run`。只有审核后才用 `--apply --confirm 主机/操作/item`，bootstrap 的 item 是组件，account 追加 /用户名，service 追加 /动作，有 Compose 时再追加 /目录，upload、download、sync 追加 /远端绝对路径（保留绝对路径的起始斜线）。例如 `--host demo service --item worker --action restart --dry-run` 的确认串为 demo/service/worker/restart。确认串只用于防误触，每次仍需复核完整目标和内容。远端程序失败仅报告类型和退出码，SSH 超时、认证和主机密钥错误分开处理。
