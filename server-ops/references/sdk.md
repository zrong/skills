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
