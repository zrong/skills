# 跨版本检查

先查[发布页](https://github.com/go-vikunja/vikunja/releases)和[版本策略](https://vikunja.io/docs/versions/)，按源版本到目标版本逐条记录数据库要求、镜像架构、配置键、身份认证、权限及附件存储差异。需要中间版本时每一跳重新做基线、备份和验收。以下是旧版升级的核对点，不能据此推断其他版本具备直升条件。

| 涉及版本 | 验收重点 |
| --- | --- |
| [2.5.0](https://vikunja.io/changelog/vikunja-2.5.0-was-released/) | 旧配置键的兼容映射有修复。核实现有密钥来源，将 VIKUNJA_SERVICE_JWTSECRET 迁移到 VIKUNJA_SERVICE_SECRET，保留值，避免双键冲突。分别验证旧 Token 和浏览器登录，准备重新登录。 |
| [2.6.0](https://vikunja.io/changelog/vikunja-2.6.0-was-released/) | 核对附件权限、预览、上传限制和邮件确认流程。下载原附件验证内容，未经授权不上传文件或触发验证邮件。 |
| [2.7.1](https://vikunja.io/changelog/vikunja-2.7.1-was-released/) | 既有 API Token 权限键会迁移。用相同 Token 分页核对项目、任务、完成筛选、周样本和附件，不为验收扩权。 |
| [2.9.0 和 2.9.1](https://vikunja.io/changelog/vikunja-2.9.0-was-released/) | 核对 Webhook 所有者与可见范围、链接共享密码和附件行为。使用 CalDAV 时另测已有客户端。 |

[启动时数据库迁移](https://vikunja.io/docs/database-migrations/)可能先于 API 就绪。按目标标签的 [pkg/migration](https://github.com/go-vikunja/vikunja/tree/v2.9.1/pkg/migration) 核实实际注册的编号，排除测试和非迁移文件。将应有的全部 14 位编号按空白分隔存入当前任务的受保护 outputs 文件，交给 `--migrations` 精确比对。不要硬编码某次实例的总数。若存在不适用的条件迁移，先核实原因。迁移记录不提供完整逆向恢复保证，回滚依靠同一时点的数据库和附件。
