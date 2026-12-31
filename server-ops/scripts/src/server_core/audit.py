"""远端 Python 3.8+，仅输出公开证书元数据和策略摘要。"""

import hashlib
import json
import re
import socket
import ssl
import subprocess
import urllib.request
from urllib.parse import urlsplit


def fetch(command):
    return subprocess.run(command, capture_output=True, check=True, timeout=12).stdout


def summary(der):
    raw = fetch_cert(der)
    return dict(
        sha256=hashlib.sha256(der).hexdigest(),
        issuer=raw[0],
        expires=ssl.cert_time_to_seconds(raw[1]),
    )


def fetch_cert(der):
    out = subprocess.run(
        [
            "openssl",
            "x509",
            "-inform",
            "DER",
            "-noout",
            "-issuer",
            "-enddate",
            "-nameopt",
            "multiline",
        ],
        input=der,
        capture_output=True,
        check=True,
    ).stdout.decode()
    issuer = re.search(r"organizationName\s*=\s*(.+)", out) or re.search(
        r"commonName\s*=\s*(.+)", out
    )
    return issuer.group(1) if issuer else "?", out.split("notAfter=")[-1].strip()


def policies(cfg):
    result = []
    for p in (
        cfg.get("apps", {}).get("tls", {}).get("automation", {}).get("policies", [])
    ):
        result.append(
            dict(
                subjects=p.get("subjects", []),
                issuers=[
                    dict(
                        module=i.get("module"),
                        ca=urlsplit(i.get("ca", "")).hostname or "default",
                        eab=bool(i.get("external_account")),
                    )
                    for i in p.get("issuers", [])
                ],
                renewal_window_ratio=p.get("renewal_window_ratio", "default"),
            )
        )
    return result


def names(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "host" and isinstance(v, list):
                yield from (
                    h
                    for h in v
                    if isinstance(h, str) and re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", h)
                )
            else:
                yield from names(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from names(item)


def audit(c, action):
    sudo = ["sudo", "-n"] if c.get("sudo") else []
    prefix = sudo + (["docker", "exec", c["container"]] if c.get("container") else [])
    cfg = (
        json.loads(fetch(prefix + ["wget", "-qO-", "http://127.0.0.1:2019/config/"]))
        if c.get("admin_container")
        else json.loads(
            urllib.request.build_opener(urllib.request.ProxyHandler({}))
            .open("http://127.0.0.1:2019/config/", timeout=5)
            .read()
        )
    )
    active = policies(cfg)
    sites = set(c.get("names") or names(cfg.get("apps", {}).get("http", {})))
    result = dict(policies=active, names=sorted(sites))
    if action == "issuers":
        return result
    if action == "caddy":
        config = c.get("config", "/etc/caddy/Caddyfile")
        adapted = json.loads(
            fetch(
                prefix
                + ["caddy", "adapt", "--config", config, "--adapter", "caddyfile"]
            )
        )
        result.update(
            version=fetch(prefix + ["caddy", "version"]).decode().split()[0],
            disk_policies=policies(adapted),
            same_policies=active == policies(adapted),
            same_sites=set(names(cfg.get("apps", {}).get("http", {})))
            == set(names(adapted.get("apps", {}).get("http", {}))),
        )
        result["ok"] = result["same_sites"] and result["same_policies"]
        return result
    root = c.get(
        "storage",
        "/data/caddy/certificates"
        if c.get("container")
        else "/var/lib/caddy/.local/share/caddy/certificates",
    )
    stored = []
    for filename in (
        fetch(prefix + ["find", root, "-type", "f", "-name", "*.crt"])
        .decode()
        .splitlines()
    ):
        if not filename.startswith(root + "/") or not filename.endswith(".crt"):
            continue
        try:
            pem = (
                fetch(prefix + ["cat", filename])
                .decode()
                .split("-----END CERTIFICATE-----")[0]
                + "-----END CERTIFICATE-----"
            )
            stored.append(
                dict(
                    name=filename.split("/")[-1][:-4],
                    **summary(ssl.PEM_cert_to_DER_cert(pem)),
                )
            )
        except Exception:
            stored.append({"error": "parse"})
    result.update(stored=stored, sites=[])
    for name in sorted(sites):
        try:
            # 原站只取指纹，公开链和域名另由操作端验证
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            with (
                socket.create_connection(
                    (c.get("connect", "127.0.0.1"), c.get("port", 443)), timeout=4
                ) as sock,
                ctx.wrap_socket(sock, server_hostname=name) as conn,
            ):
                result["sites"].append(
                    dict(name=name, origin=summary(conn.getpeercert(True)))
                )
        except Exception as exc:
            result["sites"].append(dict(name=name, error=type(exc).__name__))
    return result
