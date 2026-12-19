# 验证

按 SKILL.md 设置环境，令 TMPDIR 指向当前目录下 outputs/tmp/disk-cleaner 中的现有私有目录。测试工作目录需要在本人实际主目录内。使用临时数据，不向真实目录执行清理。

```sh
uv run --project "$SKILL_DIR/scripts" python -m compileall -q "$SKILL_DIR/scripts/disk_cleaner"
uv run --project "$SKILL_DIR/scripts" python -m unittest discover -s "$SKILL_DIR/scripts/tests" -v
```

检查配置优先级、路径隔离、缓存失效、权限缺口、硬链接、重复组、模拟中断、目录替换、过期、锁冲突、模拟进程、归档恢复、脱敏和远端适配器。macOS 本机用 status、emergency、scan、diff 和 report 验证真实数据。核对 diskutil 的容器余量，确认无数据卷重复计算。浏览器检查筛选、下钻、导出选择和匿名展示。测试临时卷不可用时不能声称覆盖跨卷和断盘恢复。

单机性能目标为状态 2 秒、应急 5 秒、快速 15 秒、全盘 300 秒、增量 60 秒、比较 3 秒和离线报告 5 秒。记录实测目录数、文件数、覆盖缺口、峰值内存和复用比例。运行中应用、文件系统和缓存状态会改变结果。Linux、Windows 未通过首发验收。
