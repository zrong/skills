"""解析非敏感主机清单，连接配置按用途原子替换。"""

from pathlib import Path, PurePosixPath
import re
import tomllib

KEYS = "app docker containerd data bak logs tmp www".split()
PLATFORMS = {"linux", "nas", "windows", "macos"}
FIELDS = {
    "platform",
    "group",
    "layout",
    "connections",
    "services",
    "caddy",
    "tags",
    "monitor",
    "mounts",
    "description",
    "tailscale_container",
}
SAFE = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")


def require(ok, msg):
    if not ok:
        raise ValueError(msg)
    return ok


def target(value):
    require(
        isinstance(value, str)
        and 1 <= len(value.split("@")) <= 2
        and all(SAFE.fullmatch(x) for x in value.split("@")),
        "SSH 目标无效",
    )
    return value


def path(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"/[A-Za-z0-9._/-]+", value)
        and ".." not in PurePosixPath(value).parts
        and value.strip("/")
        and not value.startswith("//"),
        "需要安全的绝对路径",
    )
    return str(PurePosixPath(value))


def layout(platform, overrides):
    if platform == "windows":
        require(not overrides, "Windows 不套用 POSIX 目录")
        return {}
    require(set(overrides) <= set(KEYS + ["root"]), "目录项无效")
    root = path(overrides.get("root", "/srv"))
    return dict(root=root, **{k: path(overrides.get(k, f"{root}/{k}")) for k in KEYS})


def validate_route(route):
    require(
        isinstance(route, dict)
        and "ssh" in route
        and set(route)
        <= {
            "ssh",
            "fallback",
            "expect",
            "jump",
            "source",
            "identity",
            "machine_id_file",
        },
        "连接字段无效",
    )
    target(route["ssh"])
    if "fallback" in route:
        target(route["fallback"])
        require(
            not set(route) & {"expect", "jump", "source"}
            and "@" not in route["fallback"] + route["ssh"],
            "受限跳板须单独声明",
        )
    for key in ("expect", "jump"):
        if key in route:
            require(
                isinstance(route[key], dict)
                and set(route[key])
                <= set("hostname port user proxyjump hostkeyalias".split())
                and {"hostname", "user"} <= route[key].keys(),
                "SSH 固定项无效",
            )
    if "jump" in route:
        target(route.get("expect", {}).get("proxyjump"))
    for key in ("source", "identity"):
        if key in route:
            require(SAFE.fullmatch(route[key]), "身份约束无效")
    return route


def settings(*layers):
    out = {"platform": "linux", "layout": {}, "connections": {}}
    for data in layers:
        require(isinstance(data, dict) and data.keys() <= FIELDS, "主机字段无效")
        for k, v in data.items():
            if k in ("connections", "layout"):
                require(isinstance(v, dict), "配置必须是表")
                out[k] = {**out[k], **v}
            else:
                out[k] = v
    require(out["platform"] in PLATFORMS, "平台无效")
    out["layout"] = layout(out["platform"], out["layout"])
    for name, route in out["connections"].items():
        require(SAFE.fullmatch(name), "用途无效")
        validate_route(route)
    for k in ("services", "tags", "monitor", "mounts"):
        require(
            isinstance(out.get(k, []), list)
            and all(isinstance(v, str) for v in out.get(k, [])),
            "列表字段无效",
        )
    for mount in out.get("mounts", []):
        path(mount)
    for service in out.get("services", []):
        require(SAFE.fullmatch(service), "服务名无效")
    if "tailscale_container" in out:
        require(SAFE.fullmatch(out["tailscale_container"]), "容器名无效")
    if "caddy" in out:
        c = out["caddy"]
        require(
            isinstance(c, dict)
            and set(c)
            <= set(
                "container config storage sudo names port connect admin_container".split()
            ),
            "Caddy 字段无效",
        )
        for k in ("config", "storage"):
            if k in c:
                path(c[k])
        require(
            isinstance(c.get("admin_container", False), bool)
            and (not c.get("admin_container") or "container" in c),
            "容器控制地址无效",
        )
        require(
            isinstance(c.get("port", 443), int)
            and 1 <= c.get("port", 443) <= 65535
            and SAFE.fullmatch(c.get("connect", "localhost")),
            "证书探测地址无效",
        )
        if "container" in c:
            require(SAFE.fullmatch(c["container"]), "容器名无效")
        require(
            isinstance(c.get("sudo", False), bool)
            and isinstance(c.get("names", []), list)
            and all(SAFE.fullmatch(n) for n in c.get("names", [])),
            "站点无效",
        )
    return out


class Inventory:
    def __init__(self, source):
        raw = (
            tomllib.loads(Path(source).read_text())
            if not isinstance(source, dict)
            else source
        )
        require(
            set(raw) <= {"defaults", "groups", "hosts"}
            and isinstance(raw.get("hosts"), dict)
            and raw["hosts"],
            "清单缺少 hosts 或含未知字段",
        )
        self.hosts = {}
        defaults = raw.get("defaults", {})
        groups = raw.get("groups", {})
        for key, layer in groups.items():
            require(SAFE.fullmatch(key), "组名无效")
            settings(defaults, layer)
        for name, item in raw["hosts"].items():
            require(SAFE.fullmatch(name), "主机名无效")
            group = item.get("group")
            require(group is None or group in groups, "未知组")
            host = settings(defaults, groups.get(group, {}), item)
            require("default" in host["connections"], "需要 default 连接")
            self.hosts[name] = host

    def get(self, name, overrides=None):
        require(name in self.hosts, "未知主机")
        data = self.hosts[name]
        if overrides:
            require(set(overrides) <= set(KEYS), "只允许覆盖目录")
            data = {
                **data,
                "layout": layout(data["platform"], {**data["layout"], **overrides}),
            }
        return data
