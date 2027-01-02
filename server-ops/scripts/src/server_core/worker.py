"""仅向经清单验证的 Linux 节点发送本地可信模块和内存参数。"""

import json
from pathlib import Path

from . import require

_BOOT = """
import json,sys,types
payload=json.load(sys.stdin)
for name,source in payload['modules'].items():
    mod=types.ModuleType(name)
    sys.modules[name]=mod
    exec(compile(source,name,'exec'),mod.__dict__)
report={'stage':'source'}
try:
    getattr(mod,payload['entry'])(payload['args'],report)
    report.pop('stage',None)
except Exception:
    report={'error':report['stage']}
print(json.dumps(report))
"""


def run_worker(node, modules, entry, args, *, timeout=90):
    """模块按依赖顺序传入，最后一个模块提供 entry(args, report)。仅供可信适配器使用。"""
    require(node.host["platform"] in ("linux", "nas"), "仅支持 Linux")
    require(modules and entry.isidentifier(), "需要可信模块与入口")
    code = {}
    for file in modules:
        p = Path(file)
        require(
            p.suffix == ".py" and p.stem.isidentifier() and p.stem not in code,
            "模块名无效",
        )
        code[p.stem] = p.read_text(encoding="utf-8")
    data = json.dumps(dict(modules=code, entry=entry, args=args)).encode()
    raw = node.run(["python3", "-IB", "-c", _BOOT], data=data, timeout=timeout)
    result = json.loads(raw)
    require(isinstance(result, dict), "需要 JSON 对象")
    return result
