"""历史保存聚合统计，不保存文件正文。"""

import datetime as dt
import json
import sqlite3
import time
import uuid
import zlib

DAY = 86400


def pack(data):
    return zlib.compress(json.dumps(data, ensure_ascii=False).encode())


def unpack(blob):
    return json.loads(zlib.decompress(blob))


class History:
    def __init__(self, state):
        self.path = state / "history.sqlite3"
        if self.path.is_symlink() or (
            self.path.exists()
            and (not self.path.is_file() or self.path.stat().st_nlink != 1)
        ):
            raise ValueError("历史数据库路径不安全")
        if not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=False)
        self.db = sqlite3.connect(self.path, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS scans(id TEXT PRIMARY KEY,ts REAL,machine TEXT,disk TEXT,root TEXT,
          mode TEXT,origin TEXT,free INTEGER,capacity INTEGER,payload BLOB);
        CREATE INDEX IF NOT EXISTS recent ON scans(machine,disk,ts);
        CREATE TABLE IF NOT EXISTS alerts(k TEXT PRIMARY KEY,ts REAL);
        CREATE TABLE IF NOT EXISTS operations(ts REAL,kind TEXT,result BLOB);
        """)

    def add(self, data, root, mode, origin="measured", ts=None, key=None):
        d = data["disk"]
        key = key or uuid.uuid4().hex[:16]
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO scans VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    ts or time.time(),
                    d["machine_id"],
                    d["disk_id"],
                    str(root),
                    mode,
                    origin,
                    d["available_bytes"],
                    d["capacity_bytes"],
                    pack(data),
                ),
            )
        return key

    def rows(self, d, days=90, root=None, mode=None):
        query = "SELECT id,ts,root,mode,origin,free,capacity FROM scans WHERE machine=? AND disk=? AND ts>=?"
        args = [d["machine_id"], d["disk_id"], time.time() - days * DAY]
        for name, val in [("root", root), ("mode", mode)]:
            if val is not None:
                query += " AND " + name + "=?"
                args.append(str(val))
        return [dict(x) for x in self.db.execute(query + " ORDER BY ts", args)]

    def get(self, key):
        row = self.db.execute("SELECT payload FROM scans WHERE id=?", (key,)).fetchone()
        if not row or not row[0]:
            raise ValueError("无此快照或明细已按保留策略过期")
        return unpack(row[0])

    def record(self, kind, result):
        with self.db:
            self.db.execute(
                "INSERT INTO operations VALUES(?,?,?)",
                (time.time(), kind, pack(result)),
            )

    def ops(self, days):
        return [
            dict(ts=t, kind=k, result=unpack(r))
            for t, k, r in self.db.execute(
                "SELECT * FROM operations WHERE ts>=? ORDER BY ts DESC",
                (time.time() - days * DAY,),
            )
        ]

    def usage(self, cfg):
        total = 0
        for parent in (cfg.state, cfg.data, cfg.cache):
            for p in parent.rglob("*"):
                if p.is_file() and not p.is_symlink():
                    total += p.stat().st_size
        return dict(total_bytes=total, over_budget=total > 10**9)

    def maintain(self, r, cfg):
        now = time.time()
        buckets = set()
        with self.db:
            for x in self.db.execute(
                'SELECT * FROM scans WHERE origin="measured" ORDER BY ts DESC'
            ):
                age = (now - x["ts"]) / DAY
                date = dt.date.fromtimestamp(x["ts"])
                if age < r.get("daily_snapshots", 30):
                    unit = date
                elif age < 7 * r.get("weekly_snapshots", 26):
                    unit = date.isocalendar()[:2]
                elif age < 30.44 * r.get("monthly_snapshots", 24):
                    unit = (date.year, date.month, 0)
                else:
                    unit = None
                k = (x["machine"], x["disk"], x["mode"], x["root"], unit)
                if not unit or k in buckets and age > 1:
                    self.db.execute("DELETE FROM scans WHERE id=?", (x["id"],))
                buckets.add(k)
            if self.usage(cfg)["over_budget"]:
                self.db.execute(
                    'UPDATE scans SET payload=NULL WHERE ts<? AND origin="measured"',
                    (now - 30 * DAY,),
                )
        self.db.execute("VACUUM")
        expired = 0
        for plan in (cfg.state / "plans").iterdir():
            if (
                len(plan.name) == 64
                and all(c in "abcdef0123456789" for c in plan.name)
                and plan.is_file()
                and not plan.is_symlink()
                and now - plan.stat().st_mtime > 2 * DAY
            ):
                from .safety import read_plan

                if read_plan(cfg.state, plan.name)["expires"] < now:
                    plan.unlink()
                    expired += 1
        return dict(expired_plans=expired, **self.usage(cfg))

    def compare(self, a, b):
        old, new = self.get(a), self.get(b)
        for f in ["disk_id", "machine_id"]:
            if old["disk"][f] != new["disk"][f]:
                raise ValueError("磁盘或机器不同")

        def index(data):
            return {
                x["path"]: x["allocated_bytes"] for x in data.get("directories", [])
            }

        x, y = index(old), index(new)
        changes = [
            dict(
                path=k,
                previous_bytes=x[k],
                allocated_bytes=y[k],
                growth_bytes=y[k] - x[k],
            )
            for k in x.keys() & y.keys()
            if x[k] != y[k]
        ]
        return dict(
            before=a,
            after=b,
            consumed_bytes=(
                old["disk"]["available_bytes"] - new["disk"]["available_bytes"]
                if None
                not in (old["disk"]["available_bytes"], new["disk"]["available_bytes"])
                else None
            ),
            changes=sorted(changes, key=lambda v: -v["growth_bytes"]),
            newly_observed=sorted(y.keys() - x.keys()),
            no_longer_observed=sorted(x.keys() - y.keys()),
            note="仅比较共同覆盖目录。父子目录不能相加，缺失项不视为零。",
        )

    def warnings(self, d, t, notify=False, changes=None, directories=None):
        rows = self.rows(d, 30)
        free = d["available_bytes"] / 1e9
        total = d["capacity_bytes"] / 1e9
        out = {}
        if free < min(t.get("critical_free_gb", 30), total * 0.05):
            out["critical"] = "剩余空间严重不足"
        elif free < min(t.get("warning_free_gb", 100), total * 0.15):
            out["warning"] = "剩余空间不足"
        now = time.time()
        prev = [
            r
            for r in rows
            if r["free"] is not None and DAY * 0.75 < now - r["ts"] < DAY * 1.25
        ]
        if prev and prev[-1]["free"] / 1e9 - free >= t.get("daily_growth_gb", 20):
            out["growth"] = "一天内新增占用过高"
        if changes:
            for c in changes:
                if c["growth_bytes"] >= t.get("directory_growth_gb", 10) * 1e9:
                    out["directory"] = "一天内目录快速增长：" + c["path"]
                    break
        points = {int(r["ts"] // DAY): r for r in rows if r["origin"] == "measured"}
        if len(points) >= 4:
            first = list(points.values())[0]
            days = (now - first["ts"]) / DAY
            rate = (first["free"] / 1e9 - free) / max(days, 0.01)
            if days >= 3 and rate > 0 and free / rate < t.get("exhaustion_days", 7):
                out["forecast"] = (
                    f"按 {days:.1f} 天净增长 {rate:.2f} GB/天估算，约 {free / rate:.1f} 天耗尽"
                )
        if directories:
            by_path = {item["path"]: item["allocated_bytes"] for item in directories}
            for op in self.ops(7):
                for item in op["result"].get("results", []):
                    if (
                        item.get("status") == "completed"
                        and item.get("allocated_bytes", 0) > 0
                        and by_path.get(item["path"], 0)
                        >= 0.8 * item["allocated_bytes"]
                    ):
                        out["rebound"] = (
                            "七日内已恢复原占用的八成或以上：" + item["path"]
                        )
        if notify:
            with self.db:
                for k in list(out):
                    key = d["machine_id"] + d["disk_id"] + k
                    row = self.db.execute(
                        "SELECT ts FROM alerts WHERE k=?", (key,)
                    ).fetchone()
                    if row and now - row[0] < t.get("cooldown_hours", 24) * 3600:
                        del out[k]
                    else:
                        self.db.execute(
                            "INSERT OR REPLACE INTO alerts VALUES(?,?)", (key, now)
                        )
        return out
