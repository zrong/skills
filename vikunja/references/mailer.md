# 邮件服务

先核对[目标版本配置](https://vikunja.io/docs/config-options/)和邮件服务商要求。由调用方在私有环境指定凭据来源，沿用现有秘密管理。复用其他服务的邮件账号需单独得到授权。不把主机、账号、发件地址、口令、完整环境变量或其他项目的配置写入公共 Skill、命令行或报告。

- 确认 VIKUNJA_MAILER_ENABLED、HOST、PORT、USERNAME、PASSWORD 和 FROMEMAIL 对应的实际生效配置。各项均使用 VIKUNJA_MAILER_ 前缀。要求证书和主机名验证，禁止 SKIPTLSVERIFY。按实际协议使用 SSL 或 FORCESTARTTLS，避免明文认证。
- `upgrade_verify.py --deep --smtp` 在已选择的主机读取容器环境并调用 server-ops 的 SMTP 探针。仅在获准认证测试后追加 `--smtp`。不会发送邮件。成功只说明从宿主机完成 TLS 和账号认证，不能证明容器网络、发件地址授权或实际收件。配置来自文件或外部秘密管理且无法确认时停止自动检查。
- 如需验证实际投递，先确认收件人、测试内容和发送授权。演练始终关闭邮件、提醒和 Webhook，不复制生产通知凭据。
