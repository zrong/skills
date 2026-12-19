# 故障排查

磁盘极满时不要安装依赖。使用系统 df 与 diskutil info /System/Volumes/Data。已有 Python 3.13+ 环境时，用已就绪的 uv 项目运行，无需联网或同步。

```sh
uv run --offline --no-sync --project "$SKILL_DIR/scripts" python -B -I -c 'import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("disk_cleaner",run_name="__main__")' "$SKILL_DIR/scripts" emergency --non-interactive
```

没有可用 uv 环境时仅执行系统只读检查。应急入口不创建历史库和哈希库。

- 读取受限时只报告已覆盖范围。不要改动系统保护。未挂载的远端盘或下载占位符不要作为扫描入口。
- 数据库异常先关闭其他会话，导出或备份原库；不要重置历史或授权。计划编号不符、目录身份改变、规则变化或超时时重建计划。
- 扫描锁占用时先查询历史，不重复启动。确认持有进程已经结束后再试，不能直接删锁。较大目录请用更小范围分批预检。
- 预览服务有监督器时只报告，不用信号反复停止。原生缓存工具影响范围过大时只建议，不用递归删除替代。
- 磁盘回收有延迟，分批比较 APFS 容器余量、快照、仍打开的文件和虚拟盘。无可恢复副本时不得承诺恢复。
