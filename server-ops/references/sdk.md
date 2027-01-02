# 作为库使用

消费项目声明 server-core，统一升级上下游并验证，禁止复制实现。

```toml
[project]
name = "example-client"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = ["server-core"]

[tool.uv.sources]
server-core = { git = "https://github.com/zrong/skills.git", branch = "main", subdirectory = "server-ops/scripts" }
```

```python
from server_core import Server
from server_core.operations import observe
s = Server.from_inventory("inventory.toml", "demo")
print(observe(s, "storage"))
print(s.upload("release.tar", "/srv/tmp/release.tar"))
```

列表参数的 `s.run(["hostname"])` 使用 shlex 引用。字符串是可信脚本，不能拼接外部输入。`s.script(body)` 经 stdin 运行 POSIX 指令，Windows 使用 UTF-16LE 编码的 PowerShell。输出为 bytes。非零抛出 CalledProcessError，超时抛出 TimeoutExpired。仅上报受控错误分类。SDK 的 run、script 直接执行，由适配器负责写入授权。

## Linux 与 NAS 批量读取

```python
from server_core.inspection import inspect_files

report = inspect_files(s, mount="/mnt/example", root="/mnt/example/archive",
                       paths=["第一份.mp4", "第二份.mp4"], timeout=300)
```

一次 SSH 调用，远端需要 Python 3.8+、Linux /proc/self/fdinfo 和实际独立挂载。适配器提供可信挂载与根目录，文件名经 JSON 标准输入传送，每批 0 到 256 项。空批次检查挂载和 free_bytes。每项返回 path、status，成功项包含 size_bytes 和 sha256。complete 为假时必须核查失败项。读取前后对比文件标识、时间与字节数，检测到变化的项不返回哈希。此检查不能代替执行写操作时的重新核验。无法确认挂载时停止。

传入 duration=True 可为 MP4 同时获取 duration_seconds（十进制秒字符串）。远端从 PATH 或 ~/.local/bin 找到 ffprobe。测时限定 MOV/MP4 解封装，使用已打开的文件描述符和 file 协议，不能将用户提供的媒体路径当成外部 URL。单文件测时超时 30 秒。缺工具、时长非法、读取过程变化均视为失败。其他类型文件只支持指纹和大小检查。

Windows 的 Server.script 支持用 stdin 传入字节，PowerShell 端可通过 [Console]::In.ReadToEnd() 读取受控的 ASCII JSON，避免将数据拼接到脚本或命令行。POSIX 的脚本本身占用标准输入，不接受附加数据。

## 可信远端模块与邮件认证

`server_core.worker.run_worker(node, modules, entry, args, timeout=90)` 供服务适配器使用。node 由 `Server.from_inventory` 构造。modules 为本地已审查 Python 文件，按依赖顺序排列，文件名作为模块名，最后一个模块的 entry 接收参数字典与报告字典。只接受代码中确定的本地模块和入口，严禁从外部请求、清单字段或远端响应拼装代码。远端需 Linux 或 NAS 和兼容模块的 Python 3。通过 SSH 标准输入传送模块与 JSON 参数，不落盘。报告须只含脱敏字段，失败阶段必须是固定枚举。调用方不得打印原始异常、命令输入或未经校验的结果。

`server_core.smtp_probe.authenticate(host, port, username, password, implicit=False)` 验证服务器证书、TLS 和 SMTP 认证。默认先 STARTTLS，implicit=True 从连接开始使用 TLS。仅认证成功返回，不发信。需明确授权认证测试，适配器从目标服务既有受保护配置读取参数，禁止传入命令行、记录认证交互或返回凭据。
