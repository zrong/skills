"""只读、无重定向的 API 验收。"""

import hashlib
import json
import re
import urllib.parse
import urllib.request

from _common import _task_in_range, _week_range


def check(ok):
    if not ok:
        raise ValueError("验收条件不满足")


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Audit:
    def __init__(self, base, key, *, internal=False):
        url = urllib.parse.urlsplit(base)
        check(
            url.hostname
            and not url.username
            and not url.password
            and not url.query
            and not url.fragment
        )
        check(url.path.endswith("/api/v1") and key)
        check(
            url.scheme == "https"
            or (
                url.scheme == "http"
                and (internal or url.hostname in ("localhost", "127.0.0.1", "::1"))
            )
        )
        self.base, self.key = base, key
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        )

    def get(self, route, binary=False):
        headers = {} if route == "info" else {"Authorization": "Bearer " + self.key}
        req = urllib.request.Request(self.base + "/" + route, headers=headers)
        with self.opener.open(req, timeout=20) as res:
            check(res.status == 200)
            if binary:
                check(res.headers.get_content_type() != "text/html")
                checksum = hashlib.sha256()
                for block in iter(lambda: res.read(1024 * 1024), b""):
                    checksum.update(block)
                return checksum.hexdigest()
            return json.load(res), res.headers.get("x-pagination-total-pages")

    def version(self):
        version = self.get("info")[0]["version"].lstrip("v")
        check(re.fullmatch(r"\d+\.\d+\.\d+", version))
        return version

    def rows(self, route, **filters):
        seen = {}
        for page in range(1, 10001):
            query = urllib.parse.urlencode(dict(page=page, per_page=50, **filters))
            rows, pages = self.get(route + "?" + query)
            check(isinstance(rows, list))
            for row in rows:
                key = row["id"]
                check(type(key) is int and key > 0 and key not in seen)
                seen[key] = row
            if pages is not None:
                check(int(pages) >= 0)
                if page >= int(pages):
                    return seen
                check(rows)
            elif not rows or len(rows) < 50:
                return seen
        raise ValueError("分页未结束")

    def snapshot(self, week, attachments=False, links=None):
        projects = self.rows("projects")
        tasks = self.rows("tasks")
        done = self.rows("tasks", filter="done = true")
        check(all(t["done"] is True for t in done.values()))
        check(set(done) == {i for i, t in tasks.items() if t["done"]})
        result = dict(
            projects=len(projects),
            tasks=len(tasks),
            done=len(done),
            content=digest(
                [[i, p["title"]] for i, p in sorted(projects.items())]
                + [
                    [
                        i,
                        t["project_id"],
                        t["title"],
                        t.get("description") or "",
                        t["done"],
                    ]
                    for i, t in sorted(tasks.items())
                ]
            ),
        )
        if week:
            start, end = _week_range(week)
            check(start.strftime("%G-W%V") == week)
            sample = sorted(
                i for i, t in tasks.items() if _task_in_range(t, start, end)
            )
            result.update(week=week, week_tasks=len(sample), week_digest=digest(sample))
        if attachments:
            if links is None:
                links = [
                    (i, a["id"], a["file"]["id"])
                    for i, t in tasks.items()
                    for a in (t.get("attachments") or [])
                ]
            hashes = []
            for task, attachment, file_id in sorted(links):
                check(
                    all(type(i) is int and i > 0 for i in (task, attachment, file_id))
                )
                checksum = self.get(
                    "tasks/%d/attachments/%d" % (task, attachment), binary=True
                )
                hashes.append([task, attachment, file_id, checksum])
            result.update(attachments=len(hashes), attachment_digest=digest(hashes))
        return result
