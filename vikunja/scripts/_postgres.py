"""只在 inventory 选定的 Docker 主机上运行。数据库只读检查和快照。"""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from _audit import check, digest


def docker(*args, data=b"", env=None, timeout=120, logs=False):
    return subprocess.run(
        ["docker", *args],
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if logs else subprocess.PIPE,
        check=True,
        env=env,
        timeout=timeout,
    ).stdout


def inspect(ref, kind="container"):
    (record,) = json.loads(docker(kind, "inspect", ref))
    return record


def safe_name(name):
    check(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", name))
    return name


class Database:
    def __init__(self, container, user, name):
        self.container, self.user, self.name = (
            container,
            safe_name(user),
            safe_name(name),
        )

    def query(self, sql):
        return (
            docker(
                "exec",
                "-i",
                self.container,
                "psql",
                "-XqAtw",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                self.user,
                "-d",
                self.name,
                data=sql.encode(),
            )
            .decode()
            .strip()
        )

    def read(self, sql):
        return self.query(
            "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SET LOCAL statement_timeout='30s'; SET LOCAL lock_timeout='3s'; "
            + sql
            + "; ROLLBACK;"
        )

    def snapshot(self):
        values = self.read("""
        SELECT NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
        FROM pg_roles WHERE rolname=current_user;
        SELECT count(*) FROM users;
        SELECT count(*) FROM buckets;
        SELECT count(*) FROM api_tokens;
        SELECT json_agg(id ORDER BY id) FROM migration WHERE id ~ '^[0-9]{14}$';
        SELECT json_agg(json_build_array(id,title) ORDER BY id) FROM projects;
        SELECT json_agg(json_build_array(id,project_id,title,coalesce(description,''),done) ORDER BY id) FROM tasks;
        SELECT json_agg(json_build_array(id,size) ORDER BY id) FROM files;
        SELECT coalesce(json_agg(json_build_array(task_id,id,file_id) ORDER BY task_id,id),'[]') FROM task_attachments
        """).splitlines()
        role, users, buckets, tokens, migrations, projects, tasks, files, links = values
        ids = json.loads(migrations)
        check(ids and len(ids) == len(set(ids)))
        projects, tasks, files, links = [
            json.loads(s or "[]") for s in (projects, tasks, files, links)
        ]
        summary = dict(
            users=int(users),
            buckets=int(buckets),
            tokens=int(tokens),
            projects=len(projects),
            tasks=len(tasks),
            done=sum(row[-1] for row in tasks),
            files=len(files),
            attachments=len(links),
            content=digest([projects, tasks, files, links]),
        )
        return (
            dict(restricted=role == "t", data=summary, migrations=ids),
            dict(files),
            links,
        )

    def dump(self):
        result = docker(
            "exec",
            self.container,
            "pg_dump",
            "-w",
            "-Fc",
            "--lock-wait-timeout=5s",
            "-U",
            self.user,
            "-d",
            self.name,
        )
        check(result.startswith(b"PGDMP"))
        return result


def source(args):
    directory = args["directory"]
    check(os.path.realpath(directory) == directory)
    cid = (
        docker(
            "compose",
            "--project-directory",
            directory,
            "ps",
            "--quiet",
            args["service"],
        )
        .decode()
        .strip()
    )
    check(re.fullmatch("[a-f0-9]{12,64}", cid))
    app = inspect(cid)
    labels = app["Config"]["Labels"]
    check(
        labels["com.docker.compose.project.working_dir"] == directory
        and labels["com.docker.compose.service"] == args["service"]
        and app["State"]["Running"]
        and app["Image"] == args["image_id"]
    )
    env = dict(pair.split("=", 1) for pair in app["Config"]["Env"] if "=" in pair)
    check(env["VIKUNJA_SERVICE_PUBLICURL"].rstrip("/") + "/api/v1" == args["base"])
    check(
        env["VIKUNJA_DATABASE_TYPE"] == "postgres"
        and env.get("VIKUNJA_DATABASE_PORT", "5432") == "5432"
    )
    pg = inspect(args["postgres"])
    check(pg["State"]["Running"] and app["Id"] != pg["Id"])
    host = env["VIKUNJA_DATABASE_HOST"]
    check(
        any(
            net in app["NetworkSettings"]["Networks"]
            and host
            in [pg["Name"].lstrip("/"), info["IPAddress"], *(info.get("Aliases") or [])]
            for net, info in pg["NetworkSettings"]["Networks"].items()
        )
    )
    db = Database(
        pg["Id"], env["VIKUNJA_DATABASE_USER"], env["VIKUNJA_DATABASE_DATABASE"]
    )
    check(db.read("SHOW port") == "5432")
    (mount,) = [m for m in app["Mounts"] if m["Destination"] == "/app/vikunja/files"]
    check(mount["Type"] == "bind")
    root = Path(mount["Source"])
    check(root.resolve() == root and root.parent == Path(directory))
    return app, pg, db, root, env


def file_snapshot(root, sizes, keep=False):
    hashes, contents = {}, {}
    check(not root.is_symlink() and root.is_dir())
    for path in root.iterdir():
        check(not path.is_symlink())
        if path.name == ".tmp" and path.is_dir() and not any(path.iterdir()):
            continue
        check(re.fullmatch("[1-9][0-9]*", path.name) and path.is_file())
        index = int(path.name)
        checksum = hashlib.sha256()
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
            check(os.fstat(f.fileno()).st_size == sizes[index])
            if keep:
                contents[index] = f.read()
                checksum.update(contents[index])
            else:
                for block in iter(lambda: f.read(1024 * 1024), b""):
                    checksum.update(block)
        hashes[index] = checksum.hexdigest()
    check(set(hashes) == set(sizes))
    return hashes, contents


def evidence(db, root, keep=False):
    snap, sizes, links = db.snapshot()
    if keep:
        check(
            sum(sizes.values()) <= 128 * 1024**2
            and int(db.read("SELECT pg_database_size(current_database())"))
            <= 256 * 1024**2
        )
    hashes, files = file_snapshot(root, sizes, keep)
    snap["data"].update(
        file_digest=digest(hashes),
        attachment_digest=digest(
            [[task, attachment, i, hashes[i]] for task, attachment, i in sorted(links)]
        ),
    )
    return snap, files, links


def smtp(env):
    prefix = "VIKUNJA_MAILER_"
    cfg = {k[len(prefix) :]: v for k, v in env.items() if k.startswith(prefix)}
    check(cfg["ENABLED"] == "true" and cfg.get("SKIPTLSVERIFY", "false") == "false")
    from smtp_probe import authenticate

    implicit = cfg.get("SSL", "false") == "true"
    check(implicit or cfg.get("FORCESTARTTLS") == "true")
    authenticate(
        cfg["HOST"],
        int(cfg["PORT"]),
        cfg["USERNAME"],
        cfg["PASSWORD"],
        implicit=implicit,
    )


def verify(args, report):
    app, pg, db, root, env = source(args)
    report["stage"] = "runtime"
    logs = docker(
        "logs",
        "--since",
        app["State"]["StartedAt"],
        "--tail",
        "500",
        app["Id"],
        logs=True,
    )
    check(
        not app["RestartCount"]
        and not re.search(rb"(?i)(fatal|panic:|migrat[^\n]*(fail|error))", logs)
    )
    report["stage"] = "database"
    snap, _, _ = evidence(db, root)
    check(not args["require_restricted"] or snap["restricted"])
    report.update(database=snap, restarts=0)
    if args["smtp"]:
        report["stage"] = "smtp"
        smtp(env)
        report["smtp"] = "authenticated"
    current = inspect(app["Id"])["State"]
    check(current["Running"] and current["StartedAt"] == app["State"]["StartedAt"])
