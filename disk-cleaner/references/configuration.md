# 配置和隐私

使用 doctor 查看当前绝对路径。默认按 XDG_CONFIG_HOME、XDG_STATE_HOME、XDG_DATA_HOME、XDG_CACHE_HOME 加 disk-cleaner 子目录，依次回退到 ~/.config、~/.local/state、~/.local/share、~/.cache。使用本人私有目录，权限 700，数据文件 600。当前机器与磁盘指纹仅用于本地分组。个人设置不能由项目授予删除权限。

仓库共享模板按 SKILL.md 指定顺序读取首个配置。无论项目是否提供配置，都加载全局 ~/.agents/agent_config.toml 的 [disk_cleaner] 保护项及 config_dir。相对 protect 路径按调用目录解释，建议使用绝对路径。外部服务自行管理凭据。

个人目录内先加载 config.toml，再按文件名加载 rules.d/*.toml，最后加载 profiles/名称.toml。保护和规则取并集，阈值、扫描选项按键覆盖。--profile 优先于 machines 主机名映射、个人 profile 和 default。使用 rules list 检查。修改配置前必须有用户明确同意。无任意命令、自动删除或授权字段。

```toml
profile = "default"
protect = ["~/Documents/Protected"]
[scan]
quick_paths = ["~/.npm/_cacache", "~/Library/Caches/Homebrew/downloads"]
exclude = ["*/Confidential"]
[thresholds]
warning_free_gb = 100
critical_free_gb = 30
daily_growth_gb = 20
directory_growth_gb = 10
exhaustion_days = 7
cooldown_hours = 24
[retention]
daily_snapshots = 30
weekly_snapshots = 26
monthly_snapshots = 24
```

[示例规则](../assets/rules/example.toml)可复制到 rules.d。pattern 为完整路径 fnmatch 表达式，星号可跨目录。protect 阻止清理，ignore 同时跳过扫描，recommend 仅建议。keep_latest 按同级修改时间保留，keep_days 以最近修改时间计算。无法自动确认验收状态时 protect_accepted=true 整组保护。配置变化须重建计划。

history.sqlite3 存放压缩聚合与操作记录，plans/ 保存有效清单和日志。archives.sqlite3 位于数据目录。缓存保存扫描分片和哈希，关闭扫描后可重建。history 导出私有历史，report --sanitized 导出脱敏分析。maintenance 默认展示维护范围，加 --confirm 才压缩历史和移除过期两日以上的计划文件，保留日志。超 1 GB 软上限提示并优先收缩旧明细，手动保存的报告和归档不自动删除。删除持久库会丢失趋势、授权信息和恢复索引，须先导出并单独确认。
