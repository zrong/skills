"""外部验证走系统信任链，内部证书使用调用方显式指定的 CA。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import socket
import ssl
import subprocess
from .inventory import SAFE, require


def http_status(host, uri="/", ip=None, port=443, timeout=12):
    require(SAFE.fullmatch(host) and uri.startswith("/"), "URL 参数异常")
    args = [
        "curl",
        "-q",
        "--noproxy",
        "*",
        "--max-time",
        str(timeout),
        "-so",
        "/dev/null",
        "-w",
        "%{http_code}",
    ]
    if ip:
        import ipaddress

        args += ["--resolve", f"{host}:{port}:{ipaddress.ip_address(ip)}"]
    result = subprocess.run(
        [*args, f"https://{host}:{port}{uri}"], capture_output=True, timeout=timeout + 2
    )
    return (
        int(result.stdout) if not result.returncode and result.stdout.isdigit() else 0
    )


def probe(name, port=443, address=None, ca=None):
    ctx = ssl.create_default_context(cafile=ca)
    with (
        socket.create_connection((address or name, port), timeout=7) as sock,
        ctx.wrap_socket(sock, server_hostname=name) as s,
    ):
        cert = s.getpeercert()
        issuer = dict(x for pair in cert["issuer"] for x in pair)
        return dict(
            issuer=issuer.get("organizationName", issuer.get("commonName", "?")),
            expires=int(ssl.cert_time_to_seconds(cert["notAfter"])),
            sha256=hashlib.sha256(s.getpeercert(True)).hexdigest(),
        )


def compare(report, days=None, public=True):
    now = datetime.now(timezone.utc).timestamp()

    def one(entry):
        name = entry["name"]
        live = entry.get("origin", {})
        if live:
            entry["days"] = int((live["expires"] - now) // 86400)
            entry["stored_match"] = any(
                c.get("sha256") == live["sha256"] for c in report.get("stored", [])
            )
        if public:
            try:
                entry["external"] = probe(name)
            except (OSError, ValueError) as exc:
                entry["external"] = {"error": type(exc).__name__}
            entry["match"] = bool(
                live and entry["external"].get("sha256") == live["sha256"]
            )
        return entry

    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(one, report["sites"]))
    report["ok"] = bool(rows) and all(
        x.get("days", -1) >= 0 and x.get("match", True) and x.get("stored_match")
        for x in rows
    )
    report["checked"] = len(rows)
    report["sites"] = [
        x
        for x in rows
        if days is None
        or x.get("days", -1) <= days
        or not x.get("match", True)
        or not x.get("stored_match")
    ]
    if days is not None:
        report["stored_count"] = len(report.pop("stored", []))
        report.pop("names", None)
        report.pop("policies", None)
    return report


def migration_plan(row, new_issuer, old_sha256):
    """仅对既有的外部和源站证据作判定，不调用 CA。"""
    live = row.get("origin", {})
    external = row.get("external", {})
    ready = bool(
        live.get("sha256")
        and live["sha256"] == external.get("sha256")
        and live.get("issuer") == new_issuer
        and row.get("stored_match")
        and live.get("expires", 0) > datetime.now(timezone.utc).timestamp()
        and live["sha256"] != old_sha256
    )
    return dict(
        verified=ready,
        next="review-old-certificate" if ready else "verify-new-certificate",
        automatic_revocation=False,
    )
